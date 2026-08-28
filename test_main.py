import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from influxdb_client.client.write_api import SYNCHRONOUS

from hicube_neo_client import HiCubeNeoSample
from main import (
    AppSettings,
    ConfigurationError,
    DryRunWriter,
    EmptySampleError,
    InfluxConfig,
    InfluxDBWriter,
    SnapshotCollector,
    SourceSettings,
    build_influx_record,
    load_influx_config,
    load_settings,
    next_poll_deadline,
    run_application,
)


def sample(**overrides: Any) -> HiCubeNeoSample:
    values: dict[str, Any] = {
        "observed_at": datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
        "device_id": "device-1",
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


def app_settings(*, threshold: int = 3, reconnect_delay_s: float = 0) -> AppSettings:
    return AppSettings(
        measurement="HiCubeNeo",
        interval_s=30,
        reconnect_delay_s=reconnect_delay_s,
        exception_threshold=threshold,
        auth_path=Path("auth.toml"),
        source=SourceSettings(
            endpoint="opc.tcp://device:4840",
            device_id="station-1",
            timeout_s=5,
        ),
    )


def test_build_influx_record_maps_exact_station_schema() -> None:
    record = build_influx_record(sample(), measurement="HiCubeNeo")

    assert record == {
        "measurement": "HiCubeNeo",
        "tags": {"source": "HiCube Neo", "Device ID": "device-1"},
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
            "G1 Pressure[mbar]": 1.2e-6,
        },
        "time": sample().observed_at,
    }


def test_build_influx_record_omits_missing_optional_fields() -> None:
    record = build_influx_record(
        sample(p1_drive_current_a=None, p1_error_code=None),
        measurement="HiCubeNeo",
    )

    assert "P1 Drive Current[A]" not in record["fields"]
    assert "P1 Error Code" not in record["fields"]
    assert record["fields"]["P1 Actual Speed[Hz]"] == 1000.0


def test_build_influx_record_rejects_empty_or_naive_sample() -> None:
    empty = HiCubeNeoSample(
        observed_at=datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
        device_id="device-1",
    )
    with pytest.raises(EmptySampleError):
        build_influx_record(empty, measurement="HiCubeNeo")

    naive = sample(observed_at=datetime(2026, 1, 2, 3, 4))
    with pytest.raises(ValueError, match="timezone-aware"):
        build_influx_record(naive, measurement="HiCubeNeo")


def test_load_settings_validates_source_and_resolves_auth_path(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        """
measurement = "HiCubeNeo"
interval_s = 30
reconnect_delay_s = 10
exception_threshold = 3
auth_path = "private/auth.toml"

[source]
endpoint = "opc.tcp://192.0.2.1:4840"
device_identifier = "station-1"
timeout_s = 5
""".strip(),
        encoding="utf-8",
    )

    settings = load_settings(settings_path)

    assert settings.measurement == "HiCubeNeo"
    assert settings.auth_path == (tmp_path / "private/auth.toml").resolve()
    assert settings.source == SourceSettings(
        endpoint="opc.tcp://192.0.2.1:4840",
        device_id="station-1",
        timeout_s=5,
    )


@pytest.mark.parametrize(
    ("source_lines", "message"),
    [
        (
            'endpoint = "http://device"\ndevice_identifier = "station"\ntimeout_s = 5',
            "endpoint",
        ),
        (
            'endpoint = "opc.tcp://device:4840"\ndevice_identifier = ""\ntimeout_s = 5',
            "device_identifier",
        ),
        (
            'endpoint = "opc.tcp://device:4840"\ndevice_identifier = "station"\ntimeout_s = true',
            "timeout_s",
        ),
    ],
)
def test_load_settings_rejects_invalid_source(
    tmp_path: Path,
    source_lines: str,
    message: str,
) -> None:
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        f"""
measurement = "HiCubeNeo"
interval_s = 30
reconnect_delay_s = 0
exception_threshold = 3

[source]
{source_lines}
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=message):
        load_settings(settings_path)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("interval_s", "true", "interval_s"),
        ("interval_s", "0", "positive"),
        ("reconnect_delay_s", "-1", "nonnegative"),
        ("exception_threshold", "false", "positive integer"),
    ],
)
def test_load_settings_rejects_invalid_common_numbers(
    tmp_path: Path,
    key: str,
    value: str,
    message: str,
) -> None:
    common = {
        "measurement": '"HiCubeNeo"',
        "interval_s": "30",
        "reconnect_delay_s": "0",
        "exception_threshold": "3",
    }
    common[key] = value
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        f"""
measurement = {common['measurement']}
interval_s = {common['interval_s']}
reconnect_delay_s = {common['reconnect_delay_s']}
exception_threshold = {common['exception_threshold']}

[source]
endpoint = "opc.tcp://device:4840"
device_identifier = "station"
timeout_s = 5
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=message):
        load_settings(settings_path)


def test_load_influx_config_separates_client_options_and_bucket(
    tmp_path: Path,
) -> None:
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
    state: dict[str, Any] = {}

    class FakeWriteApi:
        def write(self, **kwargs: Any) -> None:
            state["write"] = kwargs

    class FakeInfluxClient:
        def __init__(self, **kwargs: Any) -> None:
            state["client_options"] = kwargs

        def write_api(self, *, write_options: Any) -> FakeWriteApi:
            state["write_options"] = write_options
            return FakeWriteApi()

        def close(self) -> None:
            state["closed"] = True

    monkeypatch.setattr("main.influxdb_client.InfluxDBClient", FakeInfluxClient)

    async def run() -> None:
        config = InfluxConfig(
            client_options={"url": "https://example.invalid", "token": "token"},
            org="org",
            bucket="bucket",
        )
        writer = InfluxDBWriter(config)
        record = {"measurement": "HiCubeNeo", "fields": {"value": 1.0}}

        assert await writer.write(record) is True
        await writer.close()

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

    asyncio.run(run())


class FakeClient:
    def __init__(
        self,
        reads: list[HiCubeNeoSample | Exception],
        *,
        close_errors: list[Exception] | None = None,
    ) -> None:
        self.reads = reads
        self.close_errors = close_errors or []
        self.connect_calls = 0
        self.close_calls = 0
        self.read_calls = 0
        self.is_connected = False

    async def connect(self) -> None:
        self.connect_calls += 1
        self.is_connected = True

    async def read_sample(self) -> HiCubeNeoSample:
        self.read_calls += 1
        result = self.reads.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def close(self) -> None:
        self.close_calls += 1
        self.is_connected = False
        if self.close_errors:
            raise self.close_errors.pop(0)


class FakeWriter:
    def __init__(self, *, result: bool = True, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.records: list[dict[str, Any]] = []
        self.close_calls = 0

    async def write(self, record: dict[str, Any]) -> bool:
        if self.error is not None:
            raise self.error
        self.records.append(record)
        return self.result

    async def close(self) -> None:
        self.close_calls += 1


def test_source_failure_gets_one_reconnect_and_retry() -> None:
    async def run() -> None:
        client = FakeClient([OSError("first"), sample()])
        writer = FakeWriter()
        collector = SnapshotCollector(app_settings(), client, writer)

        record = await collector.poll_once(1)

        assert record["measurement"] == "HiCubeNeo"
        assert client.connect_calls == 2
        assert client.close_calls == 1
        assert client.read_calls == 2
        assert len(writer.records) == 1

    asyncio.run(run())


def test_cleanup_failure_does_not_skip_the_source_retry() -> None:
    async def run() -> None:
        client = FakeClient(
            [OSError("first read"), sample()],
            close_errors=[OSError("disconnect failed")],
        )
        writer = FakeWriter()
        collector = SnapshotCollector(app_settings(), client, writer)

        await collector.poll_once(1)

        assert client.close_calls == 1
        assert client.connect_calls == 2
        assert client.read_calls == 2
        assert len(writer.records) == 1

    asyncio.run(run())


def test_lifetime_failures_do_not_reset_after_success() -> None:
    async def run() -> None:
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
        collector = SnapshotCollector(app_settings(threshold=2), client, writer)

        assert await collector.run_cycle(1) is False
        assert collector.lifetime_exception_count == 1
        assert await collector.run_cycle(2) is True
        assert collector.lifetime_exception_count == 1
        with pytest.raises(OSError, match="b2"):
            await collector.run_cycle(3)
        assert collector.lifetime_exception_count == 2

    asyncio.run(run())


def test_run_closes_source_and_writer_after_failure() -> None:
    async def run() -> None:
        client = FakeClient([sample()])
        writer = FakeWriter(error=RuntimeError("write failed"))
        collector = SnapshotCollector(app_settings(), client, writer)

        with pytest.raises(RuntimeError, match="write failed"):
            await collector.run(once=True, stop_event=asyncio.Event())

        assert client.close_calls == 1
        assert writer.close_calls == 1

    asyncio.run(run())


def test_writer_failure_counts_toward_lifetime_threshold() -> None:
    async def run() -> None:
        client = FakeClient([sample(), sample()])
        writer = FakeWriter(error=RuntimeError("write failed"))
        collector = SnapshotCollector(app_settings(threshold=2), client, writer)

        assert await collector.run_cycle(1) is False
        with pytest.raises(RuntimeError, match="write failed"):
            await collector.run_cycle(2)
        assert collector.lifetime_exception_count == 2

    asyncio.run(run())


def test_writer_closes_even_when_source_close_fails() -> None:
    class CloseFailingClient(FakeClient):
        async def close(self) -> None:
            await super().close()
            raise OSError("source close failed")

    async def run() -> None:
        client = CloseFailingClient([sample()])
        writer = FakeWriter()
        collector = SnapshotCollector(app_settings(), client, writer)

        with pytest.raises(OSError, match="source close failed"):
            await collector.close()
        assert writer.close_calls == 1

    asyncio.run(run())


def test_dry_run_does_not_construct_influx_writer_or_read_auth(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        settings_path = tmp_path / "settings.toml"
        settings_path.write_text(
            """
measurement = "HiCubeNeo"
interval_s = 30
reconnect_delay_s = 0
exception_threshold = 3
auth_path = "missing-auth.toml"

[source]
endpoint = "opc.tcp://device:4840"
device_identifier = "station-1"
timeout_s = 5
""".strip(),
            encoding="utf-8",
        )
        fake_client = FakeClient([sample()])

        def client_factory(**_: Any) -> FakeClient:
            return fake_client

        def writer_factory(_: Any) -> FakeWriter:
            raise AssertionError("dry-run constructed an InfluxDB writer")

        args = argparse.Namespace(
            settings=settings_path,
            once=True,
            dry_run=True,
        )
        result = await run_application(
            args,
            client_factory=client_factory,
            writer_factory=writer_factory,
        )

        assert result == 0
        assert fake_client.read_calls == 1
        assert fake_client.close_calls == 1

    asyncio.run(run())


def test_next_poll_deadline_uses_cycle_start_and_recovers_from_overrun() -> None:
    assert next_poll_deadline(previous=10, now=12, interval_s=5) == 15
    assert next_poll_deadline(previous=10, now=17, interval_s=5) == 22


def test_continuous_run_stops_and_cleans_up_without_an_extra_poll() -> None:
    class StoppingWriter(FakeWriter):
        def __init__(self, stop_event: asyncio.Event) -> None:
            super().__init__()
            self.stop_event = stop_event

        async def write(self, record: dict[str, Any]) -> bool:
            result = await super().write(record)
            self.stop_event.set()
            return result

    async def run() -> None:
        stop_event = asyncio.Event()
        client = FakeClient([sample()])
        writer = StoppingWriter(stop_event)
        collector = SnapshotCollector(app_settings(), client, writer)

        await collector.run(once=False, stop_event=stop_event)

        assert client.read_calls == 1
        assert client.close_calls == 1
        assert writer.close_calls == 1

    asyncio.run(run())


def test_dry_run_writer_returns_false_and_closes() -> None:
    async def run() -> None:
        writer = DryRunWriter()
        assert await writer.write({"measurement": "test"}) is False
        await writer.close()

    asyncio.run(run())
