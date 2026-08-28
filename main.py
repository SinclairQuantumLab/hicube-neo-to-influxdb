"""Poll Pfeiffer HiCube Neo snapshots and relay them to InfluxDB."""

from __future__ import annotations

import argparse
import asyncio
import math
import signal
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import influxdb_client
from influxdb_client.client.write_api import SYNCHRONOUS

from hicube_neo_client import HiCubeNeoClient, HiCubeNeoSample

DEFAULT_SETTINGS_PATH = Path("settings.toml")
DEFAULT_AUTH_PATH = Path("imaq-secret/auth.toml")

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
class SourceSettings:
    endpoint: str
    device_id: str
    timeout_s: float


@dataclass(frozen=True)
class AppSettings:
    measurement: str
    interval_s: float
    reconnect_delay_s: float
    exception_threshold: int
    auth_path: Path
    source: SourceSettings


@dataclass(frozen=True)
class InfluxConfig:
    client_options: dict[str, Any]
    org: str
    bucket: str


class SnapshotSource(Protocol):
    @property
    def is_connected(self) -> bool: ...

    async def connect(self) -> None: ...

    async def read_sample(self) -> HiCubeNeoSample: ...

    async def close(self) -> None: ...


class RecordWriter(Protocol):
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


def _read_toml(path: Path, *, label: str) -> dict[str, Any]:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigurationError(
            f"could not load {label}: {type(error).__name__}: {error}"
        ) from error


def load_settings(path: str | Path) -> AppSettings:
    settings_path = Path(path).expanduser().resolve()
    values = _read_toml(settings_path, label="settings")

    measurement = _string(values, "measurement", scope="settings")
    threshold = values.get("exception_threshold")
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold <= 0:
        raise ConfigurationError(
            "settings.exception_threshold must be a positive integer"
        )
    source_values = values.get("source")
    if not isinstance(source_values, dict):
        raise ConfigurationError("settings must contain a [source] table")

    endpoint = _string(source_values, "endpoint", scope="settings.source")
    try:
        parsed_endpoint = urlsplit(endpoint)
        port = parsed_endpoint.port
    except ValueError as error:
        raise ConfigurationError(f"settings.source.endpoint is invalid: {error}") from error
    if (
        parsed_endpoint.scheme != "opc.tcp"
        or not parsed_endpoint.hostname
        or port is None
        or parsed_endpoint.username is not None
        or parsed_endpoint.password is not None
    ):
        raise ConfigurationError(
            "settings.source.endpoint must be opc.tcp://HOST:PORT without credentials"
        )

    device_id = _string(
        source_values,
        "device_identifier",
        scope="settings.source",
    )
    timeout_s = _number(
        source_values,
        "timeout_s",
        scope="settings.source",
        positive=True,
    )

    auth_value = values.get("auth_path", str(DEFAULT_AUTH_PATH))
    if not isinstance(auth_value, str) or not auth_value.strip():
        raise ConfigurationError("settings.auth_path must be a nonempty path string")
    auth_path = Path(auth_value).expanduser()
    if not auth_path.is_absolute():
        auth_path = settings_path.parent / auth_path

    return AppSettings(
        measurement=measurement,
        interval_s=_number(
            values,
            "interval_s",
            scope="settings",
            positive=True,
        ),
        reconnect_delay_s=_number(
            values,
            "reconnect_delay_s",
            scope="settings",
            positive=False,
        ),
        exception_threshold=threshold,
        auth_path=auth_path.resolve(),
        source=SourceSettings(
            endpoint=endpoint,
            device_id=device_id,
            timeout_s=timeout_s,
        ),
    )


def load_influx_config(path: str | Path) -> InfluxConfig:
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


def build_influx_record(
    sample: HiCubeNeoSample,
    *,
    measurement: str,
) -> dict[str, Any]:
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
        "measurement": measurement,
        "tags": {"source": "HiCube Neo", "Device ID": sample.device_id},
        "fields": fields,
        "time": sample.observed_at,
    }


class InfluxDBWriter:
    def __init__(self, config: InfluxConfig) -> None:
        self._client = influxdb_client.InfluxDBClient(**config.client_options)
        self._write_api = self._client.write_api(write_options=SYNCHRONOUS)
        self.org = config.org
        self.bucket = config.bucket

    async def write(self, record: Mapping[str, Any]) -> bool:
        await asyncio.to_thread(
            self._write_api.write,
            bucket=self.bucket,
            org=self.org,
            record=dict(record),
        )
        return True

    async def close(self) -> None:
        await asyncio.to_thread(self._client.close)


class DryRunWriter:
    async def write(self, record: Mapping[str, Any]) -> bool:
        return False

    async def close(self) -> None:
        return None


def next_poll_deadline(*, previous: float, now: float, interval_s: float) -> float:
    """Return the next monotonic cycle-start deadline without catch-up overlap."""

    candidate = previous + interval_s
    return candidate if candidate > now else now + interval_s


class SnapshotCollector:
    def __init__(
        self,
        settings: AppSettings,
        client: SnapshotSource,
        writer: RecordWriter,
    ) -> None:
        self.settings = settings
        self.client = client
        self.writer = writer
        self.lifetime_exception_count = 0

    async def _read_with_recovery(self) -> HiCubeNeoSample:
        try:
            if not self.client.is_connected:
                await self.client.connect()
            return await self.client.read_sample()
        except Exception as first_error:
            log_warn(
                "Source read failed; replacing the connection before one retry: "
                f"{type(first_error).__name__}: {first_error}"
            )
        if self.settings.reconnect_delay_s:
            await asyncio.sleep(self.settings.reconnect_delay_s)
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
        sample = await self._read_with_recovery()
        record = build_influx_record(
            sample,
            measurement=self.settings.measurement,
        )
        uploaded = await self.writer.write(record)
        if uploaded:
            log(f"Iteration {iteration}: uploaded one snapshot")
        else:
            log(f"Iteration {iteration}: dry-run record, not uploaded: {record!r}")
        return record

    async def run_cycle(self, iteration: int) -> bool:
        try:
            await self.poll_once(iteration)
            return True
        except Exception as error:
            self.lifetime_exception_count += 1
            count = self.lifetime_exception_count
            threshold = self.settings.exception_threshold
            log_error(
                f"Iteration {iteration} failed ({count}/{threshold} lifetime): "
                f"{type(error).__name__}: {error}"
            )
            if count >= threshold:
                raise
            return False

    async def run(self, *, once: bool, stop_event: asyncio.Event) -> None:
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
        try:
            await self.client.close()
        finally:
            await self.writer.close()


def build_parser() -> argparse.ArgumentParser:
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
    settings = load_settings(args.settings)
    client = client_factory(
        endpoint=settings.source.endpoint,
        device_id=settings.source.device_id,
        timeout_s=settings.source.timeout_s,
    )
    writer: RecordWriter = (
        DryRunWriter()
        if args.dry_run
        else writer_factory(load_influx_config(settings.auth_path))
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
