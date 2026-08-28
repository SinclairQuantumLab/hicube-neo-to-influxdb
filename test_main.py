"""Test synchronous settings, schema, recovery, scheduling, and cleanup."""

import argparse
import inspect
import threading
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from influxdb_client.client.write_api import SYNCHRONOUS

from hicube_neo_client import HiCubeNeoClient, HiCubeNeoSample
from main import (
    AppSettings,
    ConfigurationError,
    DryRunWriter,
    EmptySampleError,
    InfluxConfig,
    InfluxDBWriter,
    SnapshotCollector,
    build_influx_record,
    load_influx_config,
    load_settings,
    next_poll_deadline,
    run_application,
)


def sample(**overrides: Any) -> HiCubeNeoSample:
    """Build one complete normalized snapshot with optional overrides."""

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


def app_settings() -> AppSettings:
    """Return one representative validated settings object."""

    return AppSettings(
        host="192.0.2.1",
        port=4840,
        interval_s=30,
        timeout_s=10,
    )


def test_runtime_contract_is_synchronous() -> None:
    """Prevent async callables from returning to the source or relay lifecycle."""

    functions = (
        HiCubeNeoClient.connect,
        HiCubeNeoClient.read_sample,
        HiCubeNeoClient.close,
        InfluxDBWriter.write,
        InfluxDBWriter.close,
        SnapshotCollector.poll_once,
        SnapshotCollector.run_cycle,
        SnapshotCollector.run,
        run_application,
    )
    assert all(not inspect.iscoroutinefunction(function) for function in functions)


def test_build_influx_record_maps_exact_station_schema() -> None:
    """Protect the complete Grafana-visible measurement, tags, and fields."""

    record = build_influx_record(sample())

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


def test_build_influx_record_converts_mbar_to_torr() -> None:
    """Convert the verified PVViewer mbar value before naming it as Torr."""

    fields = build_influx_record(sample(g1_pressure_mbar=1.0))["fields"]

    assert fields["G1 Pressure[Torr]"] == pytest.approx(760.0 / 1013.25)
    assert "G1 Pressure[mbar]" not in fields


def test_build_influx_record_omits_missing_optional_fields() -> None:
    """Omit absent optional source attributes without renaming other fields."""

    record = build_influx_record(
        sample(p1_drive_current_a=None, p1_error_code=None),
    )

    assert "P1 Drive Current[A]" not in record["fields"]
    assert "P1 Error Code" not in record["fields"]
    assert record["fields"]["P1 Actual Speed[Hz]"] == 1000.0


def test_build_influx_record_rejects_empty_or_naive_sample() -> None:
    """Reject records without fields and timestamps without timezone context."""

    empty = HiCubeNeoSample(
        observed_at=datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
        serial_number="SN123456",
    )
    with pytest.raises(EmptySampleError):
        build_influx_record(empty)

    naive = sample(observed_at=datetime(2026, 1, 2, 3, 4))
    with pytest.raises(ValueError, match="timezone-aware"):
        build_influx_record(naive)


def test_load_settings_accepts_only_deployment_values(tmp_path: Path) -> None:
    """Load the required settings and apply the default OPC UA port."""

    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        """
host = "192.0.2.1"
interval_s = 30
timeout_s = 10
""".strip(),
        encoding="utf-8",
    )

    settings = load_settings(settings_path)

    assert settings == AppSettings(
        host="192.0.2.1",
        port=4840,
        interval_s=30,
        timeout_s=10,
    )


def test_settings_template_is_valid_toml() -> None:
    """Keep the tracked three-setting example syntactically copyable."""

    with Path("settings.toml.template").open("rb") as file:
        values = tomllib.load(file)

    assert values == {
        "host": "<HOST>",
        "interval_s": 1,
        "timeout_s": 1,
    }


@pytest.mark.parametrize(
    ("configured_host", "expected_host"),
    [
        ("192.0.2.1", "192.0.2.1"),
        ("2001:0db8::1", "2001:db8::1"),
        ("hicube-neo.local", "hicube-neo.local"),
    ],
)
def test_load_settings_accepts_hostname_or_ip_literal(
    tmp_path: Path,
    configured_host: str,
    expected_host: str,
) -> None:
    """Accept a hostname, IPv4 literal, or bare IPv6 literal as the host."""

    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        f"""
host = "{configured_host}"
interval_s = 30
timeout_s = 10
""".strip(),
        encoding="utf-8",
    )

    settings = load_settings(settings_path)

    assert settings.host == expected_host
    assert settings.port == 4840


def test_load_settings_accepts_optional_port(tmp_path: Path) -> None:
    """Use an explicit validated port instead of the OPC UA default."""

    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        """
host = "hicube-neo.local"
port = 3020
interval_s = 30
timeout_s = 10
""".strip(),
        encoding="utf-8",
    )

    settings = load_settings(settings_path)

    assert settings.host == "hicube-neo.local"
    assert settings.port == 3020


@pytest.mark.parametrize(
    ("host_value", "message"),
    [
        ('"opc.tcp://192.0.2.1"', "host"),
        ('"device.local:3020"', "settings.port"),
        ('"[2001:db8::1]"', "host"),
        ('"bad host"', "hostname"),
        ('""', "host"),
    ],
)
def test_load_settings_rejects_invalid_host(
    tmp_path: Path,
    host_value: str,
    message: str,
) -> None:
    """Reject schemes, embedded ports, brackets, and malformed hostnames."""

    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        f"""
host = {host_value}
interval_s = 30
timeout_s = 10
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=message):
        load_settings(settings_path)


def test_load_settings_rejects_legacy_ip_address_key(tmp_path: Path) -> None:
    """Require the new host key instead of silently accepting the old contract."""

    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        """
ip_address = "192.0.2.1"
interval_s = 30
timeout_s = 10
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="ip_address"):
        load_settings(settings_path)


@pytest.mark.parametrize("port_value", [True, 0, 65536, 4840.0, "4840"])
def test_load_settings_rejects_invalid_port(
    tmp_path: Path,
    port_value: object,
) -> None:
    """Require an integer TCP port in the valid range when one is supplied."""

    rendered_port = str(port_value).lower() if isinstance(port_value, bool) else repr(port_value)
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        f"""
host = "192.0.2.1"
port = {rendered_port}
interval_s = 30
timeout_s = 10
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="port"):
        load_settings(settings_path)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("interval_s", "true", "interval_s"),
        ("interval_s", "0", "positive"),
        ("timeout_s", "0", "positive"),
    ],
)
def test_load_settings_rejects_invalid_number(
    tmp_path: Path,
    key: str,
    value: str,
    message: str,
) -> None:
    """Reject nonnumeric or nonpositive interval and timeout values."""

    numbers = {"interval_s": "30", "timeout_s": "10"}
    numbers[key] = value
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        f"""
host = "192.0.2.1"
interval_s = {numbers['interval_s']}
timeout_s = {numbers['timeout_s']}
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=message):
        load_settings(settings_path)


def test_load_influx_config_separates_client_options_and_bucket(
    tmp_path: Path,
) -> None:
    """Keep the bucket out of client construction while retaining extra options."""

    auth_path = tmp_path / "auth.toml"
    auth_path.write_text(
        """
[influxdb]
url = "https://influx.example.invalid"
token = "test-token"
org = "test-org"
bucket = "test-bucket"
timeout = 15000
""".strip(),
        encoding="utf-8",
    )

    config = load_influx_config(auth_path)

    assert config == InfluxConfig(
        client_options={
            "url": "https://influx.example.invalid",
            "token": "test-token",
            "org": "test-org",
            "timeout": 15000,
        },
        org="test-org",
        bucket="test-bucket",
    )


def test_influx_writer_passes_record_options_and_closes(monkeypatch: Any) -> None:
    """Use the SDK synchronous write API directly and close its owner."""

    state: dict[str, Any] = {}

    class FakeWriteApi:
        """Capture one synchronous SDK write."""

        def write(self, **kwargs: Any) -> None:
            """Record the exact write arguments."""

            state["write"] = kwargs

    class FakeInfluxClient:
        """Capture construction, synchronous API selection, and cleanup.

        The fake records SDK-facing arguments in shared test state and returns
        a local write API. It never reads credentials from disk, opens a
        network connection, or sends an InfluxDB request.
        """

        def __init__(self, **kwargs: Any) -> None:
            """Record client options without network access."""

            state["client_options"] = kwargs

        def write_api(self, *, write_options: Any) -> FakeWriteApi:
            """Return a fake API after recording synchronous mode."""

            state["write_options"] = write_options
            return FakeWriteApi()

        def close(self) -> None:
            """Record client cleanup."""

            state["closed"] = True

    monkeypatch.setattr("main.influxdb_client.InfluxDBClient", FakeInfluxClient)

    config = InfluxConfig(
        client_options={"url": "https://example.invalid", "token": "token"},
        org="org",
        bucket="bucket",
    )
    writer = InfluxDBWriter(config)
    record = {"measurement": "pfeiffer_hicube_neo", "fields": {"value": 1.0}}

    assert writer.write(record) is True
    writer.close()

    assert state == {
        "client_options": {
            "url": "https://example.invalid",
            "token": "token",
        },
        "write_options": SYNCHRONOUS,
        "write": {
            "bucket": "bucket",
            "org": "org",
            "record": record,
        },
        "closed": True,
    }


class FakeClient:
    """Provide deterministic synchronous source reads and lifecycle counts.

    Ordered entries model successful samples or transport failures. Connection
    state and call counters let recovery tests distinguish the first attempt,
    immediate replacement connection, retry, and final cleanup.
    """

    def __init__(
        self,
        reads: list[HiCubeNeoSample | Exception],
        *,
        close_errors: list[Exception] | None = None,
    ) -> None:
        """Configure ordered read results and optional cleanup errors."""

        self.reads = reads
        self.close_errors = close_errors or []
        self.connect_calls = 0
        self.close_calls = 0
        self.read_calls = 0
        self.is_connected = False

    def connect(self) -> None:
        """Record connection and mark the fake source available."""

        self.connect_calls += 1
        self.is_connected = True

    def read_sample(self) -> HiCubeNeoSample:
        """Return or raise the next configured read result."""

        self.read_calls += 1
        result = self.reads.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def close(self) -> None:
        """Record cleanup, clear connection state, and raise when configured."""

        self.close_calls += 1
        self.is_connected = False
        if self.close_errors:
            raise self.close_errors.pop(0)


class FakeWriter:
    """Capture synchronous records and optional write failures.

    The configurable Boolean result distinguishes upload from dry-run behavior,
    while a persistent exception models an unresolved InfluxDB failure. Cleanup
    calls are counted independently from writes for lifecycle assertions.
    """

    def __init__(self, *, result: bool = True, error: Exception | None = None) -> None:
        """Configure upload reporting or one persistent write error."""

        self.result = result
        self.error = error
        self.records: list[dict[str, Any]] = []
        self.close_calls = 0

    def write(self, record: dict[str, Any]) -> bool:
        """Capture a record or raise the configured error."""

        if self.error is not None:
            raise self.error
        self.records.append(record)
        return self.result

    def close(self) -> None:
        """Record writer cleanup."""

        self.close_calls += 1


def test_source_failure_gets_one_reconnect_and_retry() -> None:
    """Retry one source failure only after replacing its connection."""

    client = FakeClient([OSError("first"), sample()])
    writer = FakeWriter()
    collector = SnapshotCollector(app_settings(), client, writer)

    record = collector.poll_once(1)

    assert record["measurement"] == "pfeiffer_hicube_neo"
    assert client.connect_calls == 2
    assert client.close_calls == 1
    assert client.read_calls == 2
    assert len(writer.records) == 1


def test_uploaded_snapshot_log_includes_representative_values(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Show key station readings after a synchronous upload succeeds."""

    collector = SnapshotCollector(app_settings(), FakeClient([sample()]), FakeWriter())

    collector.poll_once(7)

    output = capsys.readouterr().out
    assert (
        "Iteration 7: uploaded one snapshot: "
        "G1 Pressure=9.00074e-07 Torr, P1 Speed=1000 Hz, "
        "P1 Error Code=000000, P2 Speed=30 Hz, P2 Error Code=000000"
    ) in output


def test_cleanup_failure_does_not_skip_the_source_retry() -> None:
    """Continue the one replacement attempt after failed source cleanup."""

    client = FakeClient(
        [OSError("first read"), sample()],
        close_errors=[OSError("disconnect failed")],
    )
    writer = FakeWriter()
    collector = SnapshotCollector(app_settings(), client, writer)

    collector.poll_once(1)

    assert client.close_calls == 1
    assert client.connect_calls == 2
    assert client.read_calls == 2
    assert len(writer.records) == 1


def test_lifetime_failures_do_not_reset_after_success() -> None:
    """Retain cumulative unresolved failures across a successful cycle."""

    client = FakeClient(
        [
            OSError("a1"),
            OSError("a2"),
            sample(),
            OSError("b1"),
            OSError("b2"),
        ]
    )
    writer = FakeWriter()
    collector = SnapshotCollector(
        app_settings(),
        client,
        writer,
        exception_threshold=2,
    )

    assert collector.run_cycle(1) is False
    assert collector.lifetime_exception_count == 1
    assert collector.run_cycle(2) is True
    assert collector.lifetime_exception_count == 1
    with pytest.raises(OSError, match="b2"):
        collector.run_cycle(3)
    assert collector.lifetime_exception_count == 2


def test_run_closes_source_and_writer_after_failure() -> None:
    """Close both owned resources after a fatal one-shot write failure."""

    client = FakeClient([sample()])
    writer = FakeWriter(error=RuntimeError("write failed"))
    collector = SnapshotCollector(app_settings(), client, writer)

    with pytest.raises(RuntimeError, match="write failed"):
        collector.run(once=True, stop_event=threading.Event())

    assert client.close_calls == 1
    assert writer.close_calls == 1


def test_writer_failure_counts_toward_lifetime_threshold() -> None:
    """Count unresolved write failures with source failures at one threshold."""

    client = FakeClient([sample(), sample()])
    writer = FakeWriter(error=RuntimeError("write failed"))
    collector = SnapshotCollector(
        app_settings(),
        client,
        writer,
        exception_threshold=2,
    )

    assert collector.run_cycle(1) is False
    with pytest.raises(RuntimeError, match="write failed"):
        collector.run_cycle(2)
    assert collector.lifetime_exception_count == 2


def test_writer_closes_even_when_source_close_fails() -> None:
    """Always close the writer when final source cleanup raises."""

    class CloseFailingClient(FakeClient):
        """Raise after performing ordinary fake source cleanup.

        The subclass preserves base connection-state and call-count behavior,
        then exposes the cleanup error. It verifies that writer cleanup remains
        in the collector's ``finally`` path when source shutdown fails.
        """

        def close(self) -> None:
            """Record cleanup and then expose a source close failure."""

            super().close()
            raise OSError("source close failed")

    client = CloseFailingClient([sample()])
    writer = FakeWriter()
    collector = SnapshotCollector(app_settings(), client, writer)

    with pytest.raises(OSError, match="source close failed"):
        collector.close()
    assert writer.close_calls == 1


def test_dry_run_does_not_construct_influx_writer_or_read_auth(
    tmp_path: Path,
) -> None:
    """Exercise the real source seam while keeping credentials and writes unused."""

    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        """
host = "192.0.2.1"
interval_s = 30
timeout_s = 10
""".strip(),
        encoding="utf-8",
    )
    fake_client = FakeClient([sample()])

    def client_factory(**kwargs: Any) -> FakeClient:
        """Validate source construction and return the fake source."""

        assert kwargs == {
            "host": "192.0.2.1",
            "port": 4840,
            "timeout_s": 10.0,
        }
        return fake_client

    def writer_factory(_: Any) -> FakeWriter:
        """Fail if dry-run attempts to construct an InfluxDB writer."""

        raise AssertionError("dry-run constructed an InfluxDB writer")

    args = argparse.Namespace(
        settings=settings_path,
        once=True,
        dry_run=True,
    )
    result = run_application(
        args,
        client_factory=client_factory,
        writer_factory=writer_factory,
    )

    assert result == 0
    assert fake_client.read_calls == 1
    assert fake_client.close_calls == 1


def test_next_poll_deadline_uses_cycle_start_and_recovers_from_overrun() -> None:
    """Preserve cycle-start deadlines and skip catch-up overlap after overrun."""

    assert next_poll_deadline(previous=10, now=12, interval_s=5) == 15
    assert next_poll_deadline(previous=10, now=17, interval_s=5) == 22


def test_continuous_run_stops_and_cleans_up_without_an_extra_poll() -> None:
    """Wake from the event and exit without starting a second cycle."""

    class StoppingWriter(FakeWriter):
        """Request collector shutdown after processing the first record.

        The inherited writer still captures the mapped point before setting the
        shared event. This models a signal arriving at the end of a cycle and
        proves that continuous mode exits without an extra poll.
        """

        def __init__(self, stop_event: threading.Event) -> None:
            """Bind the event that the first write will set."""

            super().__init__()
            self.stop_event = stop_event

        def write(self, record: dict[str, Any]) -> bool:
            """Capture the record and request a graceful stop."""

            result = super().write(record)
            self.stop_event.set()
            return result

    stop_event = threading.Event()
    client = FakeClient([sample()])
    writer = StoppingWriter(stop_event)
    collector = SnapshotCollector(app_settings(), client, writer)

    collector.run(once=False, stop_event=stop_event)

    assert client.read_calls == 1
    assert client.close_calls == 1
    assert writer.close_calls == 1


def test_dry_run_writer_returns_false_and_closes() -> None:
    """Keep the dry-run writer synchronous and resource-free."""

    writer = DryRunWriter()
    assert writer.write({"measurement": "test"}) is False
    writer.close()
