"""Test the direct relay script, schema, policy, and cleanup offline."""

from __future__ import annotations

import ast
import runpy
import signal
import sys
import time
import tomllib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import influxdb_client
import pytest

import hicube_neo_client as source_module
from hicube_neo_client import HiCubeNeoSample

SCRIPT_PATH = Path(__file__).with_name("main.py")
SETTINGS_TEMPLATE_PATH = Path(__file__).with_name("settings.toml.template")


def sample(**overrides: Any) -> HiCubeNeoSample:
    """Build one deterministic normalized station snapshot."""

    values: dict[str, Any] = {
        "observed_at": datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
        "serial_number": "SN123456",
        "p1_error_code": "000000",
        "p1_actual_speed_hz": 1000.0,
        "p1_drive_current_a": 1.25,
        "p1_pump_operating_hours_h": 123.0,
        "p1_drive_voltage_v": 24.5,
        "p1_drive_power_w": 31.0,
        "p1_pump_cycles": 9,
        "p1_pump_bottom_temperature_deg_c": 42.0,
        "p2_error_code": "000000",
        "p2_actual_speed_hz": 30.0,
        "p2_drive_current_a": 0.6,
        "p2_pump_operating_hours_h": 456.0,
        "p2_drive_voltage_v": 23.9,
        "p2_drive_power_w": 15.0,
        "p2_pump_temperature_deg_c": 37.0,
        "g1_pressure_mbar": 1.2e-6,
    }
    values.update(overrides)
    return HiCubeNeoSample(**values)


def write_settings(
    tmp_path: Path,
    *,
    host: str = "192.0.2.1",
    port: int | None = None,
    interval_s: float = 10,
    timeout_s: float = 3,
    enable_influxdb_upload: bool = True,
    enable_local_logging: bool = False,
) -> Path:
    """Write one synthetic deployment settings file for a script test."""

    settings_path = tmp_path / "settings.toml"
    port_line = "" if port is None else f"port = {port}\n"
    settings_path.write_text(
        (
            f'host = "{host}"\n'
            f"{port_line}"
            f"interval_s = {interval_s}\n"
            f"timeout_s = {timeout_s}\n"
            f"enable_influxdb_upload = {str(enable_influxdb_upload).lower()}\n"
            f"enable_local_logging = {str(enable_local_logging).lower()}\n"
        ),
        encoding="utf-8",
    )
    return settings_path


def write_auth(tmp_path: Path) -> Path:
    """Write synthetic nonsecret InfluxDB destination values."""

    auth_path = tmp_path / "imaq-secret" / "auth.toml"
    auth_path.parent.mkdir()
    auth_path.write_text(
        """
[influxdb]
url = "http://influxdb.example:8086"
token = "<SYNTHETIC_TEST_TOKEN>"
org = "lab"
bucket = "devices"
verify_ssl = false
""".strip(),
        encoding="utf-8",
    )
    return auth_path


class FakeClient:
    """Provide ordered source outcomes to one direct-script execution.

    The fake models the synchronous connection, read, reconnect-by-replacement,
    and cleanup behavior used by the top-level loop. It performs no I/O and can
    advance a deterministic clock after each read attempt.
    """

    def __init__(
        self,
        outcomes: list[HiCubeNeoSample | Exception],
        *,
        close_errors: list[Exception] | None = None,
        on_read: Callable[[], None] | None = None,
    ) -> None:
        """Store queued outcomes and initialize lifecycle counters."""

        self.outcomes = outcomes
        self.close_errors = close_errors or []
        self.on_read = on_read
        self.connected = False
        self.connect_count = 0
        self.read_count = 0
        self.close_count = 0

    @property
    def is_connected(self) -> bool:
        """Report whether the fake currently represents an open connection."""

        return self.connected

    def connect(self) -> None:
        """Record acquisition of one connection."""

        self.connected = True
        self.connect_count += 1

    def read_sample(self) -> HiCubeNeoSample:
        """Return or raise the next configured source outcome."""

        self.read_count += 1
        if self.on_read is not None:
            self.on_read()
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def close(self) -> None:
        """Record release and optionally raise a configured cleanup failure."""

        self.connected = False
        self.close_count += 1
        if self.close_errors:
            raise self.close_errors.pop(0)


class FakeWriteAPI:
    """Capture records at the synchronous InfluxDB write boundary."""

    def __init__(self, *, fail: bool = False) -> None:
        """Select write behavior and initialize captured state."""

        self.fail = fail
        self.writes: list[tuple[str, str, dict[str, object]]] = []

    def write(
        self,
        *,
        bucket: str,
        org: str,
        record: dict[str, object],
    ) -> None:
        """Capture one record or raise the configured failure."""

        if self.fail:
            raise RuntimeError("write failed")
        self.writes.append((bucket, org, record))


class FakeInfluxClient:
    """Model one InfluxDB client and expose cleanup state."""

    def __init__(self, write_api: FakeWriteAPI, options: dict[str, object]) -> None:
        """Store supplied state and initialize the close counter."""

        self.api = write_api
        self.options = options
        self.close_count = 0

    def write_api(self, *, write_options: object) -> FakeWriteAPI:
        """Return the supplied synchronous write API."""

        assert write_options is not None
        return self.api

    def close(self) -> None:
        """Record InfluxDB client cleanup."""

        self.close_count += 1


class FakeSleep:
    """Advance a deterministic clock, then interrupt after the selected waits."""

    def __init__(self, clock: list[float], *, stop_after_waits: int) -> None:
        """Share one monotonic clock and configure the wait limit."""
        self.clock = clock
        self.stop_after_waits = stop_after_waits
        self.waits: list[float] = []

    def sleep(self, seconds: float) -> None:
        """Record elapsed waiting and model Ctrl+C at the final boundary."""
        self.waits.append(seconds)
        self.clock[0] += seconds
        if len(self.waits) >= self.stop_after_waits:
            raise KeyboardInterrupt


def use_fake_source(
    monkeypatch: pytest.MonkeyPatch,
    client: FakeClient,
) -> list[dict[str, object]]:
    """Replace source construction and return captured client options."""

    captured: list[dict[str, object]] = []

    def source_factory(**options: object) -> FakeClient:
        """Capture source options and return the selected fake client."""

        captured.append(options)
        return client

    monkeypatch.setattr(source_module, "HiCubeNeoClient", source_factory)
    return captured


def use_fake_influx(
    monkeypatch: pytest.MonkeyPatch,
    write_api: FakeWriteAPI,
) -> list[FakeInfluxClient]:
    """Replace InfluxDB construction and retain every fake client."""

    created: list[FakeInfluxClient] = []

    def influx_factory(**options: object) -> FakeInfluxClient:
        """Create and retain one fake InfluxDB client."""

        client = FakeInfluxClient(write_api, options)
        created.append(client)
        return client

    monkeypatch.setattr(influxdb_client, "InfluxDBClient", influx_factory)
    return created


def run_script(
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
    *,
    signal_handlers: dict | None = None,
) -> tuple[int, dict[str, object]]:
    """Execute the production file as a script and capture its exit result."""

    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH), *arguments])
    handlers = {} if signal_handlers is None else signal_handlers
    monkeypatch.setattr(signal, "signal", handlers.__setitem__)
    try:
        namespace: dict[str, object] = runpy.run_path(
            str(SCRIPT_PATH), run_name="__main__"
        )
    except SystemExit as error:
        assert isinstance(error.code, int)
        return error.code, {}
    return 0, namespace


def test_main_is_a_direct_sequential_script() -> None:
    """Keep orchestration free of classes, functions, and a main wrapper."""

    source = SCRIPT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert not any(
        isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        for node in ast.walk(tree)
    )
    assert "if __name__" not in source
    assert "asyncio" not in source
    assert "await " not in source


def test_direct_script_help_preserves_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Expose the three documented options from the direct parser."""

    exit_code, _namespace = run_script(monkeypatch, ["--help"])

    help_text = capsys.readouterr().out
    assert exit_code == 0
    assert "--settings" in help_text
    assert "--once" in help_text
    assert "--dry-run" in help_text
    assert "--local-log" not in help_text


def test_settings_template_is_valid_toml() -> None:
    """Keep the distributed settings example directly parseable."""

    with SETTINGS_TEMPLATE_PATH.open("rb") as f:
        values = tomllib.load(f)

    assert values == {
        "host": "<HOST>",
        "interval_s": 1,
        "timeout_s": 1,
        "enable_influxdb_upload": True,
        "enable_local_logging": False,
    }


@pytest.mark.parametrize(
    ("host", "port", "expected_port"),
    [
        ("hicube-neo.local", None, 4840),
        ("2001:db8::20", 3020, 3020),
    ],
)
def test_direct_script_loads_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    port: int | None,
    expected_port: int,
) -> None:
    """Read trusted local settings directly into source construction."""

    settings_path = write_settings(tmp_path, host=host, port=port, interval_s=30)
    captured = use_fake_source(monkeypatch, FakeClient([sample()]))

    exit_code, namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once", "--dry-run"],
    )

    assert exit_code == 0
    assert captured == [{"host": host, "port": expected_port, "timeout_s": 3}]
    assert namespace["INTERVAL_s"] == 30
    assert namespace["MEASUREMENT"] == "pfeiffer_hicube_neo"
    assert namespace["EX_THRESHOLD"] == 3
    assert namespace["INFLUXDB_UPLOAD_ENABLED"] is False
    assert namespace["LOCAL_LOGGING_ENABLED"] is False


def test_direct_script_maps_complete_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Map identity, every field, types, and acquisition time without drift."""

    settings_path = write_settings(tmp_path)
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    source_client = FakeClient([sample()])
    write_api = FakeWriteAPI()
    use_fake_source(monkeypatch, source_client)
    created = use_fake_influx(monkeypatch, write_api)

    exit_code, _namespace = run_script(
        monkeypatch, ["--settings", str(settings_path), "--once"]
    )

    assert exit_code == 0
    bucket, org, record = write_api.writes[0]
    assert (bucket, org) == ("devices", "lab")
    assert created[0].options == {
        "url": "http://influxdb.example:8086",
        "token": "<SYNTHETIC_TEST_TOKEN>",
        "org": "lab",
        "verify_ssl": False,
    }
    assert record == {
        "measurement": "pfeiffer_hicube_neo",
        "tags": {"Serial number": "SN123456"},
        "fields": {
            "P1 Error Code": "000000",
            "P1 Actual Speed[Hz]": 1000.0,
            "P1 Drive Current[A]": 1.25,
            "P1 Pump Operating Hours[h]": 123.0,
            "P1 Drive Voltage[V]": 24.5,
            "P1 Drive Power[W]": 31.0,
            "P1 Pump Cycles": 9,
            "P1 Pump Bottom Temperature[degC]": 42.0,
            "P2 Error Code": "000000",
            "P2 Actual Speed[Hz]": 30.0,
            "P2 Drive Current[A]": 0.6,
            "P2 Pump Operating Hours[h]": 456.0,
            "P2 Drive Voltage[V]": 23.9,
            "P2 Drive Power[W]": 15.0,
            "P2 Pump Temperature[degC]": 37.0,
            "G1 Pressure[Torr]": pytest.approx(9.000740192450035e-7),
        },
        "time": sample().observed_at,
    }
    assert source_client.close_count == 1
    assert created[0].close_count == 1


def test_direct_script_omits_unavailable_optional_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Omit unavailable optional Values without renaming remaining fields."""

    settings_path = write_settings(tmp_path)
    client = FakeClient(
        [sample(p1_error_code=None, p1_drive_current_a=None, p2_error_code=None)]
    )
    use_fake_source(monkeypatch, client)

    exit_code, namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once", "--dry-run"],
    )

    assert exit_code == 0
    fields = namespace["fields"]
    assert isinstance(fields, dict)
    assert "P1 Error Code" not in fields
    assert "P1 Drive Current[A]" not in fields
    assert "P2 Error Code" not in fields
    assert fields["P1 Actual Speed[Hz]"] == 1000.0


def test_dry_run_bypasses_upload_and_local_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Override both enabled settings without credentials, upload, or log files."""

    settings_path = write_settings(tmp_path, enable_local_logging=True)
    monkeypatch.chdir(tmp_path)
    client = FakeClient([sample()])
    use_fake_source(monkeypatch, client)

    def fail_influx_client(**_options: object) -> object:
        """Fail if dry-run constructs an InfluxDB client."""

        raise AssertionError("dry-run constructed InfluxDB")

    monkeypatch.setattr(influxdb_client, "InfluxDBClient", fail_influx_client)

    exit_code, namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once", "--dry-run"],
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "InfluxDB upload = disabled (dry-run)." in output
    assert "Local logging = disabled (dry-run)." in output
    assert "dry-run record, not uploaded:" in output
    assert namespace["INFLUXDB_UPLOAD_ENABLED"] is False
    assert namespace["LOCAL_LOGGING_ENABLED"] is False
    assert not (tmp_path / "logs").exists()
    assert client.connect_count == 1
    assert client.close_count == 1


def test_disabled_upload_skips_auth_and_influx_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Acquire without credentials or upload when its setting is false."""

    settings_path = write_settings(tmp_path, enable_influxdb_upload=False)
    monkeypatch.chdir(tmp_path)
    client = FakeClient([sample()])
    use_fake_source(monkeypatch, client)

    def fail_influx_client(**_options: object) -> object:
        """Fail if disabled upload constructs an InfluxDB client."""

        raise AssertionError("disabled upload constructed InfluxDB")

    monkeypatch.setattr(influxdb_client, "InfluxDBClient", fail_influx_client)

    exit_code, namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once"],
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "InfluxDB upload = disabled." in output
    assert "Local logging = disabled." in output
    assert "upload disabled record, not uploaded:" in output
    assert namespace["INFLUXDB_UPLOAD_ENABLED"] is False
    assert namespace["LOCAL_LOGGING_ENABLED"] is False
    assert client.connect_count == 1
    assert client.close_count == 1


def test_source_failure_closes_connection_and_retries_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replace one failed OPC UA session before a successful local retry."""

    settings_path = write_settings(tmp_path)
    client = FakeClient([TimeoutError("first"), sample()])
    use_fake_source(monkeypatch, client)

    exit_code, _namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once", "--dry-run"],
    )

    assert exit_code == 0
    assert client.connect_count == 2
    assert client.read_count == 2
    assert client.close_count == 2


def test_recovery_continues_after_source_cleanup_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Do not lose the one retry when stale-session cleanup itself fails."""

    settings_path = write_settings(tmp_path)
    client = FakeClient(
        [TimeoutError("first"), sample()],
        close_errors=[OSError("disconnect failed")],
    )
    use_fake_source(monkeypatch, client)

    exit_code, _namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once", "--dry-run"],
    )

    assert exit_code == 0
    assert client.connect_count == 2
    assert client.read_count == 2
    assert client.close_count == 2


def test_one_shot_unresolved_failure_exits_nonzero_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail one-shot after its local retry and release the source."""

    settings_path = write_settings(tmp_path)
    client = FakeClient([TimeoutError("first"), TimeoutError("retry")])
    use_fake_source(monkeypatch, client)

    exit_code, _namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once", "--dry-run"],
    )

    assert exit_code == 1
    assert client.connect_count == 2
    assert client.read_count == 2
    assert client.close_count == 2


def test_lifetime_failure_count_does_not_reset_after_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Reach the cumulative threshold despite a successful middle cycle."""

    settings_path = write_settings(tmp_path, interval_s=1)
    client = FakeClient(
        [
            TimeoutError("cycle one"),
            TimeoutError("cycle one retry"),
            sample(),
            TimeoutError("cycle three"),
            RuntimeError("cycle three retry"),
            TimeoutError("cycle four"),
            RuntimeError("cycle four retry"),
        ]
    )
    sleeper = FakeSleep([0.0], stop_after_waits=99)
    use_fake_source(monkeypatch, client)
    monkeypatch.setattr(time, "sleep", sleeper.sleep)

    exit_code, _namespace = run_script(
        monkeypatch, ["--settings", str(settings_path), "--dry-run"]
    )

    assert exit_code == 1
    assert "(3/3 lifetime)" in capsys.readouterr().err
    assert client.connect_count == 4
    assert client.read_count == 7
    assert client.close_count == 4


def test_scheduler_uses_cycle_start_deadlines_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Subtract work time from waits, avoid overlap, and close the source."""

    settings_path = write_settings(tmp_path, interval_s=10)
    clock = [0.0]
    durations = [2.0, 3.0]

    def advance_work() -> None:
        """Advance the fake clock by the current read duration."""

        clock[0] += durations.pop(0)

    def monotonic() -> float:
        """Return the deterministic monotonic cycle clock."""

        return clock[0]

    client = FakeClient([sample(), sample()], on_read=advance_work)
    sleeper = FakeSleep(clock, stop_after_waits=2)
    use_fake_source(monkeypatch, client)
    monkeypatch.setattr(time, "sleep", sleeper.sleep)
    monkeypatch.setattr(time, "monotonic", monotonic)

    exit_code, _namespace = run_script(
        monkeypatch, ["--settings", str(settings_path), "--dry-run"]
    )

    assert exit_code == 130
    assert sleeper.waits == [8.0, 7.0]
    assert client.close_count == 1


def test_write_failure_exits_nonzero_and_closes_every_resource(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Release source and InfluxDB client after a one-shot write failure."""

    settings_path = write_settings(tmp_path)
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    source_client = FakeClient([sample()])
    write_api = FakeWriteAPI(fail=True)
    use_fake_source(monkeypatch, source_client)
    created = use_fake_influx(monkeypatch, write_api)

    exit_code, _namespace = run_script(
        monkeypatch, ["--settings", str(settings_path), "--once"]
    )

    assert exit_code == 1
    assert source_client.close_count == 1
    assert created[0].close_count == 1


def test_uploaded_snapshot_log_includes_representative_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep the user-selected concise snapshot summary after upload."""

    settings_path = write_settings(tmp_path)
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    use_fake_source(monkeypatch, FakeClient([sample()]))
    use_fake_influx(monkeypatch, FakeWriteAPI())

    exit_code, _namespace = run_script(
        monkeypatch, ["--settings", str(settings_path), "--once"]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert (
        "Iteration 1: G1 Pressure=9.00074e-07 Torr, P1 Speed=1000 Hz, "
        "P1 Error Code=000000, P2 Speed=30 Hz, P2 Error Code=000000, and more."
    ) in output


def test_local_log_tees_stdout_and_stderr_to_separate_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep terminal output while appending each stream to its own local file."""

    settings_path = write_settings(
        tmp_path,
        enable_influxdb_upload=False,
        enable_local_logging=True,
    )
    monkeypatch.chdir(tmp_path)
    use_fake_source(monkeypatch, FakeClient([TimeoutError("first"), sample()]))

    exit_code, _namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once"],
    )
    use_fake_source(monkeypatch, FakeClient([sample()]))
    second_exit_code, _namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once"],
    )

    captured = capsys.readouterr()
    stdout_log = (
        tmp_path / "logs" / "hicube-neo-to-influxdb_out.log"
    ).read_text(encoding="utf-8")
    stderr_log = (
        tmp_path / "logs" / "hicube-neo-to-influxdb_err.log"
    ).read_text(encoding="utf-8")

    assert exit_code == 0
    assert second_exit_code == 0
    assert "InfluxDB upload = disabled." in captured.out
    assert "Local logging = enabled." in captured.out
    assert "upload disabled record, not uploaded:" in captured.out
    assert stdout_log.count("upload disabled record, not uploaded:") == 2
    assert "WARNING Source read failed" in captured.err
    assert "WARNING Source read failed" in stderr_log
    assert "WARNING Source read failed" not in stdout_log
    assert "upload disabled record, not uploaded:" not in stderr_log


def test_naive_timestamp_fails_one_shot_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject a source timestamp without timezone context."""

    settings_path = write_settings(tmp_path)
    client = FakeClient([sample(observed_at=datetime(2026, 1, 2, 3, 4))])
    use_fake_source(monkeypatch, client)

    exit_code, _namespace = run_script(
        monkeypatch,
        ["--settings", str(settings_path), "--once", "--dry-run"],
    )

    assert exit_code == 1
    assert client.close_count == 1


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("phase", ["read", "upload", "sleep"])
def test_termination_interrupts_work_and_closes_resources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    signum: int,
    phase: str,
) -> None:
    """Use the registered handler at I/O boundaries without touching hardware."""
    settings_path = write_settings(tmp_path)
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    handlers = {}

    def interrupt(*args: object, **kwargs: object) -> None:
        """Deliver the selected signal through the production registration."""
        assert handlers[signum] is signal.default_int_handler
        handlers[signum](signum, None)

    source_client = FakeClient(
        [sample()], on_read=interrupt if phase == "read" else None
    )
    write_api = FakeWriteAPI()
    use_fake_source(monkeypatch, source_client)
    created = use_fake_influx(monkeypatch, write_api)
    if phase == "upload":
        monkeypatch.setattr(write_api, "write", interrupt)
    monkeypatch.setattr(time, "sleep", interrupt)

    exit_code, _ = run_script(
        monkeypatch,
        ["--settings", str(settings_path)],
        signal_handlers=handlers,
    )

    assert exit_code == 130
    assert len(write_api.writes) == (1 if phase == "sleep" else 0)
    assert source_client.close_count == created[0].close_count == 1
    assert source_client.connect_count == 1
