"""Test read-only OPC UA normalization, cleanup, and device discovery offline."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from asyncua import ua

from hicube_neo_client import (
    PVVIEWER_NAMESPACE_URI,
    TELEMETRY_NODES,
    HiCubeNeoCandidate,
    HiCubeNeoClient,
    HiCubeNeoReadError,
)
from query_device import main as query_device_main


class FakeUaClient:
    def __init__(self, owner: "FakeAsyncUAClient") -> None:
        self.owner = owner

    async def read(self, parameters: ua.ReadParameters) -> list[ua.DataValue]:
        self.owner.read_calls += 1
        self.owner.read_parameters = parameters
        if self.owner.read_results_override is not None:
            return self.owner.read_results_override
        return [
            self.owner.values[item.NodeId.Identifier]
            for item in parameters.NodesToRead
        ]


class FakeAsyncUAClient:
    def __init__(
        self,
        *,
        values: dict[str, ua.DataValue],
        namespace_index: int = 7,
        connect_error: Exception | None = None,
        namespace_error: Exception | None = None,
    ) -> None:
        self.values = values
        self.namespace_index = namespace_index
        self.connect_error = connect_error
        self.namespace_error = namespace_error
        self.url: str | None = None
        self.timeout: float | None = None
        self.auto_reconnect: bool | None = None
        self.connect_calls = 0
        self.disconnect_calls = 0
        self.namespace_uris: list[str] = []
        self.read_calls = 0
        self.read_parameters: ua.ReadParameters | None = None
        self.read_results_override: list[ua.DataValue] | None = None
        self.uaclient = FakeUaClient(self)

    async def connect(self) -> None:
        self.connect_calls += 1
        if self.connect_error is not None:
            raise self.connect_error

    async def disconnect(self) -> None:
        self.disconnect_calls += 1

    async def get_namespace_index(self, uri: str) -> int:
        self.namespace_uris.append(uri)
        if self.namespace_error is not None:
            raise self.namespace_error
        return self.namespace_index

def data_value(
    value: object,
    *,
    status: int = ua.StatusCodes.Good,
) -> ua.DataValue:
    return ua.DataValue(
        Value=ua.Variant(value),
        StatusCode=ua.StatusCode(status),
        SourceTimestamp=datetime(2026, 8, 28, 1, 2, 3, tzinfo=UTC),
        ServerTimestamp=datetime(2026, 8, 28, 1, 2, 4, tzinfo=UTC),
    )


def good_values() -> dict[str, ua.DataValue]:
    raw_values: dict[str, object] = {
        "P1_355_Serial No": "SN123456",
        "P1_303_Error code": "000000",
        "P1_309_ActualSpd": 1000,
        "P1_310_DrvCurrent": 1.249999995,
        "P1_311_OpHrsPump": 123,
        "P1_313_DrvVoltage": 24.5,
        "P1_316_DrvPower": 31,
        "P1_319_PumpCycles": 9.0,
        "P1_330_TempPmpBot": 42,
        "P2_303_Error code": "000000",
        "P2_309_ActualSpd": 30,
        "P2_310_DrvCurrent": 0.6,
        "P2_311_OpHrsPump": 456,
        "P2_313_DrvVoltage": 23.9,
        "P2_316_DrvPower": 15,
        "P2_330_TempPump": 37,
        "G1_pressure": 1.2e-6,
    }
    return {identifier: data_value(value) for identifier, value in raw_values.items()}


def make_factory(
    fake: FakeAsyncUAClient,
) -> Callable[..., FakeAsyncUAClient]:
    def factory(
        *,
        url: str,
        timeout: float,
        auto_reconnect: bool,
    ) -> FakeAsyncUAClient:
        fake.url = url
        fake.timeout = timeout
        fake.auto_reconnect = auto_reconnect
        return fake

    return factory


def test_exact_pvviewer_node_mapping_is_source_specific() -> None:
    assert PVVIEWER_NAMESPACE_URI == "urn:pvviewer:NodeOPCUA-Server"
    assert {node.attribute: node.identifier for node in TELEMETRY_NODES} == {
        "serial_number": "P1_355_Serial No",
        "p1_error_code": "P1_303_Error code",
        "p1_actual_speed_hz": "P1_309_ActualSpd",
        "p1_drive_current_a": "P1_310_DrvCurrent",
        "p1_pump_operating_hours_h": "P1_311_OpHrsPump",
        "p1_drive_voltage_v": "P1_313_DrvVoltage",
        "p1_drive_power_w": "P1_316_DrvPower",
        "p1_pump_cycles": "P1_319_PumpCycles",
        "p1_pump_bottom_temperature_deg_c": "P1_330_TempPmpBot",
        "p2_error_code": "P2_303_Error code",
        "p2_actual_speed_hz": "P2_309_ActualSpd",
        "p2_drive_current_a": "P2_310_DrvCurrent",
        "p2_pump_operating_hours_h": "P2_311_OpHrsPump",
        "p2_drive_voltage_v": "P2_313_DrvVoltage",
        "p2_drive_power_w": "P2_316_DrvPower",
        "p2_pump_temperature_deg_c": "P2_330_TempPump",
        "g1_pressure_mbar": "G1_pressure",
    }


def test_connect_resolves_namespace_uri_and_read_uses_one_batch() -> None:
    async def run() -> None:
        fake = FakeAsyncUAClient(values=good_values(), namespace_index=7)
        observed_at = datetime(2026, 8, 28, 4, 5, 6, tzinfo=UTC)
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=4.5,
            client_factory=make_factory(fake),
            clock=lambda: observed_at,
        )

        await client.connect()
        sample = await client.read_sample()

        assert fake.url == "opc.tcp://192.0.2.1:4840"
        assert fake.timeout == 4.5
        assert fake.auto_reconnect is False
        assert fake.namespace_uris == [PVVIEWER_NAMESPACE_URI]
        assert fake.read_calls == 1
        assert fake.read_parameters is not None
        assert fake.read_parameters.MaxAge == 0
        assert (
            fake.read_parameters.TimestampsToReturn
            == ua.TimestampsToReturn.Both
        )
        assert {
            item.NodeId.NamespaceIndex
            for item in fake.read_parameters.NodesToRead
        } == {7}
        assert all(
            item.AttributeId == ua.AttributeIds.Value
            for item in fake.read_parameters.NodesToRead
        )
        assert sample.observed_at == observed_at
        assert sample.serial_number == "SN123456"
        assert sample.p1_error_code == "000000"
        assert sample.p1_actual_speed_hz == 1000.0
        assert sample.p1_drive_current_a == 1.25
        assert sample.p1_pump_operating_hours_h == 123.0
        assert sample.p1_pump_cycles == 9
        assert sample.p2_actual_speed_hz == 30.0
        assert sample.g1_pressure_mbar == 1.2e-6

    asyncio.run(run())


@pytest.mark.parametrize(
    ("ip_address", "port", "endpoint"),
    [
        ("192.0.2.1", 3020, "opc.tcp://192.0.2.1:3020"),
        ("2001:db8::1", 3020, "opc.tcp://[2001:db8::1]:3020"),
    ],
)
def test_client_builds_endpoint_with_configured_port(
    ip_address: str,
    port: int,
    endpoint: str,
) -> None:
    client = HiCubeNeoClient(
        ip_address=ip_address,
        port=port,
        timeout_s=5,
    )

    assert client.endpoint == endpoint


def test_bad_required_node_fails_the_snapshot() -> None:
    async def run() -> None:
        values = good_values()
        values["P1_355_Serial No"] = data_value(
            None,
            status=ua.StatusCodes.BadNodeIdUnknown,
        )
        fake = FakeAsyncUAClient(values=values)
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )
        await client.connect()

        with pytest.raises(HiCubeNeoReadError, match="serial_number"):
            await client.read_sample()

    asyncio.run(run())


def test_missing_optional_node_is_omitted() -> None:
    async def run() -> None:
        values = good_values()
        values["P1_310_DrvCurrent"] = data_value(
            None,
            status=ua.StatusCodes.BadNodeIdUnknown,
        )
        fake = FakeAsyncUAClient(values=values)
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )
        await client.connect()

        sample = await client.read_sample()

        assert sample.p1_drive_current_a is None

    asyncio.run(run())


@pytest.mark.parametrize(
    ("identifier", "attribute", "required"),
    [
        ("P1_310_DrvCurrent", "p1_drive_current_a", False),
        ("P1_309_ActualSpd", "p1_actual_speed_hz", True),
    ],
)
def test_good_null_value_obeys_required_policy(
    identifier: str,
    attribute: str,
    required: bool,
) -> None:
    async def run() -> None:
        values = good_values()
        values[identifier] = data_value(None)
        fake = FakeAsyncUAClient(values=values)
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )
        await client.connect()

        if required:
            with pytest.raises(HiCubeNeoReadError, match=attribute):
                await client.read_sample()
        else:
            assert getattr(await client.read_sample(), attribute) is None

    asyncio.run(run())


@pytest.mark.parametrize(
    "status",
    [ua.StatusCodes.BadNoCommunication, ua.StatusCodes.UncertainLastUsableValue],
)
def test_unexpected_non_good_optional_node_still_fails(status: int) -> None:
    async def run() -> None:
        values = good_values()
        values["P1_310_DrvCurrent"] = data_value(
            None,
            status=status,
        )
        fake = FakeAsyncUAClient(values=values)
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )
        await client.connect()

        with pytest.raises(HiCubeNeoReadError, match="p1_drive_current_a"):
            await client.read_sample()

    asyncio.run(run())


def test_partial_connect_failure_is_cleaned_up_and_close_is_idempotent() -> None:
    async def run() -> None:
        fake = FakeAsyncUAClient(
            values=good_values(),
            connect_error=OSError("offline"),
        )
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )

        with pytest.raises(OSError, match="offline"):
            await client.connect()
        assert fake.disconnect_calls == 1
        assert client.is_connected is False

        await client.close()
        assert fake.disconnect_calls == 1

    asyncio.run(run())


def test_namespace_failure_is_cleaned_up() -> None:
    async def run() -> None:
        fake = FakeAsyncUAClient(
            values=good_values(),
            namespace_error=ValueError("namespace missing"),
        )
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )

        with pytest.raises(ValueError, match="namespace missing"):
            await client.connect()
        assert fake.disconnect_calls == 1
        assert client.is_connected is False

    asyncio.run(run())


def test_read_requires_connection_and_rejects_result_count_mismatch() -> None:
    async def run() -> None:
        fake = FakeAsyncUAClient(values=good_values())
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )
        with pytest.raises(HiCubeNeoReadError, match="not connected"):
            await client.read_sample()

        await client.connect()
        fake.read_results_override = [data_value(1)]
        with pytest.raises(HiCubeNeoReadError, match="number of DataValues"):
            await client.read_sample()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("identifier", "value", "message"),
    [
        ("P1_355_Serial No", "   ", "serial_number is empty"),
        ("P1_310_DrvCurrent", float("nan"), "not finite"),
        ("P1_319_PumpCycles", 1.5, "not an integral value"),
        ("P2_309_ActualSpd", True, "not numeric"),
        ("P1_303_Error code", 303, "not a string"),
    ],
)
def test_malformed_values_fail_without_becoming_influx_fields(
    identifier: str,
    value: object,
    message: str,
) -> None:
    async def run() -> None:
        values = good_values()
        values[identifier] = data_value(value)
        fake = FakeAsyncUAClient(values=values)
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
        )
        await client.connect()

        with pytest.raises(HiCubeNeoReadError, match=message):
            await client.read_sample()

    asyncio.run(run())


def test_clock_is_normalized_to_utc_and_close_is_idempotent() -> None:
    async def run() -> None:
        fake = FakeAsyncUAClient(values=good_values())
        client = HiCubeNeoClient(
            ip_address="192.0.2.1",
            timeout_s=5,
            client_factory=make_factory(fake),
            clock=lambda: datetime.fromisoformat("2026-08-28T02:00:00-05:00"),
        )
        await client.connect()

        sample = await client.read_sample()
        await client.close()
        await client.close()

        assert sample.observed_at == datetime(2026, 8, 28, 7, tzinfo=UTC)
        assert fake.disconnect_calls == 1

    asyncio.run(run())


def test_discovery_lists_open_port_candidates_and_verifies_hicube() -> None:
    async def run() -> None:
        verified = FakeAsyncUAClient(values=good_values())
        other_opcua = FakeAsyncUAClient(
            values=good_values(),
            namespace_error=ValueError("PVViewer namespace missing"),
        )
        clients = {
            "192.0.2.1": verified,
            "192.0.2.2": other_opcua,
        }
        probed: list[tuple[str, int, float]] = []

        async def tcp_probe(ip_address: str, port: int, timeout_s: float) -> bool:
            probed.append((ip_address, port, timeout_s))
            return ip_address in clients

        def client_factory(
            *,
            url: str,
            timeout: float,
            auto_reconnect: bool,
        ) -> FakeAsyncUAClient:
            ip_address = url.removeprefix("opc.tcp://").rsplit(":", 1)[0]
            client = clients[ip_address]
            client.url = url
            client.timeout = timeout
            client.auto_reconnect = auto_reconnect
            return client

        candidates = await HiCubeNeoClient.discover_devices(
            "192.0.2.0/29",
            port=3020,
            timeout_s=0.5,
            concurrency=2,
            tcp_probe=tcp_probe,
            client_factory=client_factory,
        )

        assert [candidate.ip_address for candidate in candidates] == [
            "192.0.2.1",
            "192.0.2.2",
        ]
        assert candidates[0] == HiCubeNeoCandidate(
            ip_address="192.0.2.1",
            endpoint="opc.tcp://192.0.2.1:3020",
            verified=True,
            serial_number="SN123456",
        )
        assert candidates[1].verified is False
        assert "PVViewer namespace missing" in (candidates[1].error or "")
        assert {ip_address for ip_address, _, _ in probed} == {
            f"192.0.2.{suffix}" for suffix in range(1, 7)
        }
        assert all(port == 3020 for _, port, _ in probed)

    asyncio.run(run())


def test_query_device_json_uses_library_discovery(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fake_discover(
        cls: type[HiCubeNeoClient],
        network: str,
        **options: object,
    ) -> list[HiCubeNeoCandidate]:
        assert cls is HiCubeNeoClient
        assert network == "192.0.2.1/32"
        assert options["port"] == 3020
        return [
            HiCubeNeoCandidate(
                ip_address="192.0.2.1",
                endpoint="opc.tcp://192.0.2.1:3020",
                verified=True,
                serial_number="SN123456",
            )
        ]

    monkeypatch.setattr(
        HiCubeNeoClient,
        "discover_devices",
        classmethod(fake_discover),
    )

    assert query_device_main(
        ["192.0.2.1/32", "--port", "3020", "--json"]
    ) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["port"] == 3020
    assert report["candidate_count"] == 1
    assert report["verified_hicube_neo_count"] == 1
    assert report["devices"][0]["serial_number"] == "SN123456"


def test_query_device_without_network_prints_full_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert query_device_main([]) == 2

    output = capsys.readouterr().out
    assert "Scan an explicit IP network" in output
    assert "uv run python query_device.py 192.168.50.0/24" in output
    assert "uv run python query_device.py 192.168.50.31/32" in output
    assert "never inferred or scanned automatically" in output
