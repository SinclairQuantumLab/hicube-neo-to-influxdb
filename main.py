"""Run the Pfeiffer HiCube Neo snapshot relay.

This module owns deployer settings, the fixed Grafana-visible InfluxDB schema,
poll scheduling, one source reconnect and retry, lifetime failure accounting,
signal handling, and cleanup. OPC UA protocol behavior stays in
hicube_neo_client.py.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import math
import signal
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import influxdb_client
from influxdb_client.client.write_api import SYNCHRONOUS

from hicube_neo_client import OPC_UA_PORT, HiCubeNeoClient, HiCubeNeoSample

DEFAULT_SETTINGS_PATH = Path("settings.toml")
PROJECT_ROOT = Path(__file__).resolve().parent
AUTH_PATH = PROJECT_ROOT / "imaq-secret" / "auth.toml"
MEASUREMENT = "HiCubeNeo"
EXCEPTION_THRESHOLD = 3

INFLUX_FIELDS = (
    ("p1_error_code", "P1 Error Code"),
    ("p1_actual_speed_hz", "P1 Actual Speed[Hz]"),
    ("p1_drive_current_a", "P1 Drive Current[A]"),
    ("p1_pump_operating_hours_h", "P1 Pump Operating Hours[h]"),
    ("p1_drive_voltage_v", "P1 Drive Voltage[V]"),
    ("p1_drive_power_w", "P1 Drive Power[W]"),
    ("p1_pump_cycles", "P1 Pump Cycles"),
    (
        "p1_pump_bottom_temperature_deg_c",
        "P1 Pump Bottom Temperature[degC]",
    ),
    ("p2_error_code", "P2 Error Code"),
    ("p2_actual_speed_hz", "P2 Actual Speed[Hz]"),
    ("p2_drive_current_a", "P2 Drive Current[A]"),
    ("p2_pump_operating_hours_h", "P2 Pump Operating Hours[h]"),
    ("p2_drive_voltage_v", "P2 Drive Voltage[V]"),
    ("p2_drive_power_w", "P2 Drive Power[W]"),
    ("p2_pump_temperature_deg_c", "P2 Pump Temperature[degC]"),
    ("g1_pressure_mbar", "G1 Pressure[mbar]"),
)


def _log_prefix() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def log(message: str) -> None:
    print(f"{_log_prefix()} {message}", flush=True)


def log_warn(message: str) -> None:
    print(f"{_log_prefix()} WARNING {message}", file=sys.stderr, flush=True)


def log_error(message: str) -> None:
    print(f"{_log_prefix()} ERROR {message}", file=sys.stderr, flush=True)


class ConfigurationError(ValueError):
    """Raised when deployer settings or credentials are invalid."""


class EmptySampleError(ValueError):
    """Raised when a normalized snapshot has no writable fields."""


@dataclass(frozen=True)
class AppSettings:
    """Validated settings with the OPC UA target split into host and port."""

    ip_address: str
    opc_ua_port: int
    interval_s: float
    timeout_s: float


@dataclass(frozen=True)
class InfluxConfig:
    """Validated private client options and the target organization and bucket."""

    client_options: dict[str, Any]
    org: str
    bucket: str


class SnapshotSource(Protocol):
    """Connection and snapshot interface required from the source adapter."""

    @property
    def is_connected(self) -> bool: ...

    async def connect(self) -> None: ...

    async def read_sample(self) -> HiCubeNeoSample: ...

    async def close(self) -> None: ...


class RecordWriter(Protocol):
    """Async boundary used by real and dry-run record writers."""

    async def write(self, record: Mapping[str, Any]) -> bool: ...

    async def close(self) -> None: ...


def _number(
    values: Mapping[str, Any],
    key: str,
    *,
    scope: str,
    positive: bool,
) -> float:
    value = values.get(key)
    label = f"{scope}.{key}"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigurationError(f"{label} must be finite")
    if (positive and number <= 0) or (not positive and number < 0):
        qualifier = "positive" if positive else "nonnegative"
        raise ConfigurationError(f"{label} must be {qualifier}")
    return number


def _string(values: Mapping[str, Any], key: str, *, scope: str) -> str:
    value = values.get(key)
    label = f"{scope}.{key}"
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{label} must be a nonempty string")
    return value.strip()


def _parse_ip_address(value: str) -> tuple[str, int]:
    try:
        return str(ipaddress.ip_address(value)), OPC_UA_PORT
    except ValueError:
        pass

    if value.startswith("["):
        closing_bracket = value.find("]")
        port_separator = value[closing_bracket + 1 : closing_bracket + 2]
        if closing_bracket < 0 or port_separator != ":":
            raise ConfigurationError(
                "settings.ip_address must use [IPv6_ADDRESS]:PORT"
            )
        address_text = value[1:closing_bracket]
        port_text = value[closing_bracket + 2 :]
    elif value.count(":") == 1:
        address_text, port_text = value.rsplit(":", 1)
    else:
        raise ConfigurationError(
            "settings.ip_address must be an IP address, optionally followed by :PORT"
        )

    try:
        parsed_address = ipaddress.ip_address(address_text)
    except ValueError as error:
        raise ConfigurationError(
            f"settings.ip_address contains an invalid IP address: {error}"
        ) from error
    if not port_text.isascii() or not port_text.isdecimal():
        raise ConfigurationError("settings.ip_address port must be an integer")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise ConfigurationError(
            "settings.ip_address port must be between 1 and 65535"
        )
    return str(parsed_address), port


def _read_toml(path: Path, *, label: str) -> dict[str, Any]:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigurationError(
            f"could not load {label}: {type(error).__name__}: {error}"
        ) from error


def load_settings(path: str | Path) -> AppSettings:
    """Load and validate the three deployer-controlled settings."""

    settings_path = Path(path).expanduser().resolve()
    values = _read_toml(settings_path, label="settings")

    configured_ip = _string(values, "ip_address", scope="settings")
    ip_address, opc_ua_port = _parse_ip_address(configured_ip)

    return AppSettings(
        ip_address=ip_address,
        opc_ua_port=opc_ua_port,
        interval_s=_number(
            values,
            "interval_s",
            scope="settings",
            positive=True,
        ),
        timeout_s=_number(
            values,
            "timeout_s",
            scope="settings",
            positive=True,
        ),
    )


def load_influx_config(path: str | Path) -> InfluxConfig:
    """Load private InfluxDB credentials without exposing credential values."""

    values = _read_toml(Path(path), label="InfluxDB credentials")
    table = values.get("influxdb")
    if not isinstance(table, dict):
        raise ConfigurationError("auth file must contain an [influxdb] table")
    options = dict(table)
    required = {
        key: _string(options, key, scope="influxdb")
        for key in ("url", "token", "org", "bucket")
    }
    options.update(url=required["url"], token=required["token"], org=required["org"])
    options.pop("bucket", None)
    return InfluxConfig(options, org=required["org"], bucket=required["bucket"])


def build_influx_record(sample: HiCubeNeoSample) -> dict[str, Any]:
    """Map one normalized sample to the fixed station-wide InfluxDB contract."""

    if sample.observed_at.utcoffset() is None:
        raise ValueError("sample.observed_at must be timezone-aware")
    fields = {
        influx_name: value
        for attribute, influx_name in INFLUX_FIELDS
        if (value := getattr(sample, attribute)) is not None
    }
    if not fields:
        raise EmptySampleError("sample contains no writable fields")
    return {
        "measurement": MEASUREMENT,
        "tags": {
            "source": "HiCube Neo",
            "Serial number": sample.serial_number,
        },
        "fields": fields,
        "time": sample.observed_at,
    }


class InfluxDBWriter:
    """Write snapshots synchronously in worker threads and own the client."""

    def __init__(self, config: InfluxConfig) -> None:
        self._client = influxdb_client.InfluxDBClient(**config.client_options)
        self._write_api = self._client.write_api(write_options=SYNCHRONOUS)
        self.org = config.org
        self.bucket = config.bucket

    async def write(self, record: Mapping[str, Any]) -> bool:
        """Write one point and return only after InfluxDB accepts the request."""

        await asyncio.to_thread(
            self._write_api.write,
            bucket=self.bucket,
            org=self.org,
            record=dict(record),
        )
        return True

    async def close(self) -> None:
        """Close the underlying InfluxDB client without blocking the event loop."""

        await asyncio.to_thread(self._client.close)


class DryRunWriter:
    """Exercise record construction without credentials or external writes."""

    async def write(self, record: Mapping[str, Any]) -> bool:
        """Mark a valid record as not uploaded without performing I/O."""

        return False

    async def close(self) -> None:
        """Satisfy the writer lifecycle without owning a resource."""

        return None


def next_poll_deadline(*, previous: float, now: float, interval_s: float) -> float:
    """Return the next monotonic cycle-start deadline without catch-up overlap."""

    candidate = previous + interval_s
    return candidate if candidate > now else now + interval_s


class SnapshotCollector:
    """Coordinate snapshot reads, writes, recovery, scheduling, and cleanup."""

    def __init__(
        self,
        settings: AppSettings,
        client: SnapshotSource,
        writer: RecordWriter,
        *,
        exception_threshold: int = EXCEPTION_THRESHOLD,
    ) -> None:
        self.settings = settings
        self.client = client
        self.writer = writer
        self.exception_threshold = exception_threshold
        self.lifetime_exception_count = 0

    async def _read_with_recovery(self) -> HiCubeNeoSample:
        """Read once, then replace the connection and retry exactly once."""

        try:
            if not self.client.is_connected:
                await self.client.connect()
            return await self.client.read_sample()
        except Exception as first_error:
            log_warn(
                "Source read failed; replacing the connection before one retry: "
                f"{type(first_error).__name__}: {first_error}"
            )
        try:
            await self.client.close()
        except Exception as close_error:
            log_warn(
                "Source cleanup failed during recovery; continuing with the "
                "replacement connection: "
                f"{type(close_error).__name__}: {close_error}"
            )
        await self.client.connect()
        return await self.client.read_sample()

    async def poll_once(self, iteration: int) -> dict[str, Any]:
        """Read, map, and write one snapshot without failure accounting."""

        sample = await self._read_with_recovery()
        record = build_influx_record(sample)
        uploaded = await self.writer.write(record)
        if uploaded:
            log(f"Iteration {iteration}: uploaded one snapshot")
        else:
            log(f"Iteration {iteration}: dry-run record, not uploaded: {record!r}")
        return record

    async def run_cycle(self, iteration: int) -> bool:
        """Run one continuous cycle and count an unresolved lifetime failure."""

        try:
            await self.poll_once(iteration)
            return True
        except Exception as error:
            self.lifetime_exception_count += 1
            count = self.lifetime_exception_count
            threshold = self.exception_threshold
            log_error(
                f"Iteration {iteration} failed ({count}/{threshold} lifetime): "
                f"{type(error).__name__}: {error}"
            )
            if count >= threshold:
                raise
            return False

    async def run(self, *, once: bool, stop_event: asyncio.Event) -> None:
        """Run once or on monotonic deadlines, always closing owned resources."""

        try:
            if once:
                await self.poll_once(1)
                return
            loop = asyncio.get_running_loop()
            next_poll = loop.time()
            iteration = 1
            while not stop_event.is_set():
                await self.run_cycle(iteration)
                iteration += 1
                now = loop.time()
                next_poll = next_poll_deadline(
                    previous=next_poll,
                    now=now,
                    interval_s=self.settings.interval_s,
                )
                try:
                    await asyncio.wait_for(stop_event.wait(), next_poll - now)
                except TimeoutError:
                    pass
        finally:
            await self.close()

    async def close(self) -> None:
        """Close the source first and the writer even if source cleanup fails."""

        try:
            await self.client.close()
        finally:
            await self.writer.close()


def build_parser() -> argparse.ArgumentParser:
    """Build the stable relay command-line interface."""

    parser = argparse.ArgumentParser(description="Relay Pfeiffer HiCube Neo to InfluxDB")
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS_PATH)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


async def run_application(
    args: argparse.Namespace,
    *,
    client_factory: Callable[..., SnapshotSource] = HiCubeNeoClient,
    writer_factory: Callable[[InfluxConfig], RecordWriter] = InfluxDBWriter,
) -> int:
    """Construct the configured relay, install signals, and run its lifecycle."""

    settings = load_settings(args.settings)
    client = client_factory(
        ip_address=settings.ip_address,
        port=settings.opc_ua_port,
        timeout_s=settings.timeout_s,
    )
    writer: RecordWriter = (
        DryRunWriter()
        if args.dry_run
        else writer_factory(load_influx_config(AUTH_PATH))
    )
    collector = SnapshotCollector(settings, client, writer)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    installed = []
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_number, stop_event.set)
        except (NotImplementedError, RuntimeError):
            continue
        installed.append(signal_number)
    try:
        await collector.run(once=args.once, stop_event=stop_event)
    finally:
        for signal_number in installed:
            loop.remove_signal_handler(signal_number)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and translate configuration, interrupt, and fatal failures."""

    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run_application(args))
    except ConfigurationError as error:
        log_error(f"Configuration error: {error}")
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        log_error(f"Fatal collector error: {type(error).__name__}: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
