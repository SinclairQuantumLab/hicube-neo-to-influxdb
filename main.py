"""Run the synchronous Pfeiffer HiCube Neo snapshot relay.

This module owns deployer settings, the fixed Grafana-visible InfluxDB schema,
monotonic polling, one immediate source reconnect and retry, cumulative failure
accounting, signal handling, and cleanup. Device-specific OPC UA behavior stays
in ``hicube_neo_client.py``.
"""

from __future__ import annotations

import argparse
import ipaddress
import math
import signal
import sys
import threading
import time
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any, Protocol

import influxdb_client
from influxdb_client.client.write_api import SYNCHRONOUS

from hicube_neo_client import OPC_UA_PORT, HiCubeNeoClient, HiCubeNeoSample

DEFAULT_SETTINGS_PATH = Path("settings.toml")
PROJECT_ROOT = Path(__file__).resolve().parent
AUTH_PATH = PROJECT_ROOT / "imaq-secret" / "auth.toml"
MEASUREMENT = "pfeiffer_hicube_neo"
EXCEPTION_THRESHOLD = 3
MBAR_TO_TORR = 760.0 / 1013.25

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
)


def _log_prefix() -> str:
    """Return an aware UTC prefix for one operator log line."""

    return datetime.now(UTC).isoformat(timespec="seconds")


def log(message: str) -> None:
    """Write one informational line to Supervisor-managed stdout."""

    print(f"{_log_prefix()} {message}", flush=True)


def log_warn(message: str) -> None:
    """Write one warning line to Supervisor-managed stderr."""

    print(f"{_log_prefix()} WARNING {message}", file=sys.stderr, flush=True)


def log_error(message: str) -> None:
    """Write one error line to Supervisor-managed stderr."""

    print(f"{_log_prefix()} ERROR {message}", file=sys.stderr, flush=True)


class ConfigurationError(ValueError):
    """Report invalid deployer settings or private InfluxDB configuration."""


class EmptySampleError(ValueError):
    """Report a normalized snapshot that contains no writable fields."""


@dataclass(frozen=True)
class AppSettings:
    """Hold the validated source target, polling interval, and timeout."""

    host: str
    port: int
    interval_s: float
    timeout_s: float


@dataclass(frozen=True)
class InfluxConfig:
    """Separate InfluxDB client options from the write organization and bucket."""

    client_options: dict[str, Any]
    org: str
    bucket: str


class SnapshotSource(Protocol):
    """Define the synchronous source lifecycle required by the collector.

    Implementations keep one healthy connection open across snapshot cycles.
    They expose normalized samples only after validating source quality, while
    the collector owns reconnect policy and cumulative failure accounting.
    """

    @property
    def is_connected(self) -> bool:
        """Return whether the source currently owns a usable connection."""

        ...

    def connect(self) -> None:
        """Open the source connection idempotently."""

        ...

    def read_sample(self) -> HiCubeNeoSample:
        """Read and normalize one current station snapshot."""

        ...

    def close(self) -> None:
        """Release source resources idempotently."""

        ...


class RecordWriter(Protocol):
    """Define the synchronous lifecycle shared by real and dry-run writers.

    ``write`` completes before the next snapshot can begin and distinguishes an
    uploaded point from a validated dry-run record. ``close`` releases any
    client resources owned by the implementation and must tolerate normal exit.
    """

    def write(self, record: Mapping[str, Any]) -> bool:
        """Process one mapped record and report whether it was uploaded."""

        ...

    def close(self) -> None:
        """Release writer resources idempotently."""

        ...


def _number(
    values: Mapping[str, Any],
    key: str,
    *,
    scope: str,
    positive: bool,
) -> float:
    """Read one finite numeric setting with the requested sign constraint."""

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
    """Read and trim one required nonempty string setting."""

    value = values.get(key)
    label = f"{scope}.{key}"
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{label} must be a nonempty string")
    return value.strip()


def _validate_host(value: str) -> str:
    """Validate a bare hostname or IP literal without an embedded port."""

    if "://" in value or any(character in value for character in "/?#@[]"):
        raise ConfigurationError(
            "settings.host must be a hostname or IP address without a scheme or port"
        )
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if ":" in value:
            raise ConfigurationError(
                "settings.host must not include a port; use settings.port"
            ) from None

    try:
        ascii_host = value.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise ConfigurationError("settings.host is not a valid hostname") from error
    labels = ascii_host.removesuffix(".").split(".")
    if (
        len(ascii_host) > 253
        or any(
            not label
            or len(label) > 63
            or label.startswith("-")
            or label.endswith("-")
            or any(not (character.isalnum() or character == "-") for character in label)
            for label in labels
        )
    ):
        raise ConfigurationError("settings.host is not a valid hostname")
    return ascii_host


def _port(values: Mapping[str, Any]) -> int:
    """Read an optional TCP port, defaulting to the OPC UA standard port."""

    value = values.get("port", OPC_UA_PORT)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError("settings.port must be an integer")
    if not 1 <= value <= 65535:
        raise ConfigurationError("settings.port must be between 1 and 65535")
    return value


def _read_toml(path: Path, *, label: str) -> dict[str, Any]:
    """Load one TOML file and translate parser or filesystem errors."""

    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigurationError(
            f"could not load {label}: {type(error).__name__}: {error}"
        ) from error


def load_settings(path: str | Path) -> AppSettings:
    """Load the host, optional port, polling interval, and timeout."""

    settings_path = Path(path).expanduser().resolve()
    values = _read_toml(settings_path, label="settings")
    unsupported = sorted(values.keys() - {"host", "port", "interval_s", "timeout_s"})
    if unsupported:
        names = ", ".join(unsupported)
        raise ConfigurationError(f"settings contains unsupported setting(s): {names}")

    return AppSettings(
        host=_validate_host(_string(values, "host", scope="settings")),
        port=_port(values),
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
    """Load private InfluxDB credentials without exposing their values."""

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
    """Map one normalized sample to the fixed station-wide InfluxDB contract.

    PVViewer supplies G1 pressure in mbar. The InfluxDB boundary converts that
    source value to Torr so the stored number matches the field's unit suffix.
    """

    if sample.observed_at.utcoffset() is None:
        raise ValueError("sample.observed_at must be timezone-aware")
    fields = {
        influx_name: value
        for attribute, influx_name in INFLUX_FIELDS
        if (value := getattr(sample, attribute)) is not None
    }
    if sample.g1_pressure_mbar is not None:
        fields["G1 Pressure[Torr]"] = sample.g1_pressure_mbar * MBAR_TO_TORR
    if not fields:
        raise EmptySampleError("sample contains no writable fields")
    return {
        "measurement": MEASUREMENT,
        "tags": {
            "Serial number": sample.serial_number,
        },
        "fields": fields,
        "time": sample.observed_at,
    }


def _format_snapshot_log(sample: HiCubeNeoSample) -> str:
    """Format representative station values for one concise operator log."""

    def display(value: float | str | None, unit: str = "") -> str:
        if value is None:
            return "unavailable"
        text = f"{value:.6g}" if isinstance(value, float) else str(value)
        return f"{text} {unit}" if unit else text

    pressure_torr = (
        None
        if sample.g1_pressure_mbar is None
        else sample.g1_pressure_mbar * MBAR_TO_TORR
    )
    return ", ".join(
        (
            f"G1 Pressure={display(pressure_torr, 'Torr')}",
            f"P1 Speed={display(sample.p1_actual_speed_hz, 'Hz')}",
            f"P1 Error Code={display(sample.p1_error_code)}",
            f"P2 Speed={display(sample.p2_actual_speed_hz, 'Hz')}",
            f"P2 Error Code={display(sample.p2_error_code)}",
            "and more.",
        )
    )


class InfluxDBWriter:
    """Own a synchronous InfluxDB client and confirm each completed write.

    ``write`` returns only after the configured synchronous write API accepts
    the request. The collector therefore never overlaps station snapshots or
    ambiguously retries a write whose outcome is unknown.
    """

    def __init__(self, config: InfluxConfig) -> None:
        """Construct the client and its synchronous write API."""

        self._client = influxdb_client.InfluxDBClient(**config.client_options)
        self._write_api = self._client.write_api(write_options=SYNCHRONOUS)
        self.org = config.org
        self.bucket = config.bucket

    def write(self, record: Mapping[str, Any]) -> bool:
        """Write one point and return only after InfluxDB accepts it."""

        self._write_api.write(
            bucket=self.bucket,
            org=self.org,
            record=dict(record),
        )
        return True

    def close(self) -> None:
        """Close the underlying InfluxDB client."""

        self._client.close()


class DryRunWriter:
    """Exercise record construction without credentials or external writes.

    The writer accepts an already mapped record, reports that no upload took
    place, and owns no external resource. Constructing it never reads the
    private auth file or creates an InfluxDB client.
    """

    def write(self, record: Mapping[str, Any]) -> bool:
        """Mark a valid record as not uploaded without performing I/O."""

        return False

    def close(self) -> None:
        """Satisfy the writer lifecycle without owning a resource."""

        return None


def next_poll_deadline(*, previous: float, now: float, interval_s: float) -> float:
    """Return the next monotonic cycle-start deadline without catch-up overlap."""

    candidate = previous + interval_s
    return candidate if candidate > now else now + interval_s


class SnapshotCollector:
    """Coordinate synchronous reads, writes, recovery, scheduling, and cleanup.

    A source operation gets one immediate reconnect and retry. Only an
    unresolved cycle counts toward the lifetime threshold; successes do not
    reset that count. Continuous operation schedules from monotonic cycle starts
    and waits interruptibly on a ``threading.Event`` so cycles cannot overlap.
    """

    def __init__(
        self,
        settings: AppSettings,
        client: SnapshotSource,
        writer: RecordWriter,
        *,
        exception_threshold: int = EXCEPTION_THRESHOLD,
    ) -> None:
        """Bind validated settings to one source and one record writer."""

        self.settings = settings
        self.client = client
        self.writer = writer
        self.exception_threshold = exception_threshold
        self.lifetime_exception_count = 0

    def _read_with_recovery(self) -> HiCubeNeoSample:
        """Read once, then replace the connection and retry exactly once."""

        try:
            if not self.client.is_connected:
                self.client.connect()
            return self.client.read_sample()
        except Exception as first_error:
            log_warn(
                "Source read failed; replacing the connection before one retry: "
                f"{type(first_error).__name__}: {first_error}"
            )
        try:
            self.client.close()
        except Exception as close_error:
            log_warn(
                "Source cleanup failed during recovery; continuing with the "
                "replacement connection: "
                f"{type(close_error).__name__}: {close_error}"
            )
        self.client.connect()
        return self.client.read_sample()

    def poll_once(self, iteration: int) -> dict[str, Any]:
        """Read, map, and write one snapshot without failure accounting."""

        sample = self._read_with_recovery()
        record = build_influx_record(sample)
        uploaded = self.writer.write(record)
        if uploaded:
            log(
                f"Iteration {iteration}: "
                f"{_format_snapshot_log(sample)}"
            )
        else:
            log(f"Iteration {iteration}: dry-run record, not uploaded: {record!r}")
        return record

    def run_cycle(self, iteration: int) -> bool:
        """Run one continuous cycle and count an unresolved lifetime failure."""

        try:
            self.poll_once(iteration)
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

    def run(
        self,
        *,
        once: bool,
        stop_event: threading.Event,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """Run once or on monotonic deadlines, always closing owned resources."""

        try:
            if once:
                self.poll_once(1)
                return
            next_poll = monotonic()
            iteration = 1
            while not stop_event.is_set():
                self.run_cycle(iteration)
                iteration += 1
                now = monotonic()
                next_poll = next_poll_deadline(
                    previous=next_poll,
                    now=now,
                    interval_s=self.settings.interval_s,
                )
                stop_event.wait(max(0.0, next_poll - now))
        finally:
            self.close()

    def close(self) -> None:
        """Close the source first and the writer even if source cleanup fails."""

        try:
            self.client.close()
        finally:
            self.writer.close()


def build_parser() -> argparse.ArgumentParser:
    """Build the stable relay command-line interface."""

    parser = argparse.ArgumentParser(description="Relay Pfeiffer HiCube Neo to InfluxDB")
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS_PATH)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def run_application(
    args: argparse.Namespace,
    *,
    client_factory: Callable[..., SnapshotSource] = HiCubeNeoClient,
    writer_factory: Callable[[InfluxConfig], RecordWriter] = InfluxDBWriter,
) -> int:
    """Construct the configured relay, install signals, and run its lifecycle."""

    settings = load_settings(args.settings)
    client = client_factory(
        host=settings.host,
        port=settings.port,
        timeout_s=settings.timeout_s,
    )
    writer: RecordWriter = (
        DryRunWriter()
        if args.dry_run
        else writer_factory(load_influx_config(AUTH_PATH))
    )
    collector = SnapshotCollector(settings, client, writer)
    stop_event = threading.Event()

    def request_stop(_signal_number: int, _frame: FrameType | None) -> None:
        """Translate SIGINT or SIGTERM into a graceful collector stop request."""

        stop_event.set()

    installed: list[tuple[signal.Signals, Any]] = []
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            previous_handler = signal.signal(signal_number, request_stop)
        except (OSError, RuntimeError, ValueError):
            continue
        installed.append((signal_number, previous_handler))
    try:
        collector.run(once=args.once, stop_event=stop_event)
    finally:
        for signal_number, previous_handler in installed:
            signal.signal(signal_number, previous_handler)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and translate configuration, interrupt, and fatal failures."""

    args = build_parser().parse_args(argv)
    try:
        return run_application(args)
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
