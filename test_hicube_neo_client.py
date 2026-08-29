"""Test synchronous OPC UA normalization, cleanup, and discovery offline."""

import ast
import json
import runpy
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from asyncua import ua
from asyncua.sync import Client as SyncClient

import hicube_neo_client
from hicube_neo_client import (
    PVVIEWER_NAMESPACE_URI,
    TELEMETRY_NODES,
    HiCubeNeoCandidate,
    HiCubeNeoClient,
    HiCubeNeoReadError,
)

QUERY_SCRIPT_PATH = Path(__file__).with_name("query_device.py")


def run_query_script(
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
) -> tuple[int, dict[str, object]]:
    """Execute the production discovery CLI and capture its exit result."""

    monkeypatch.setattr(sys, "argv", [str(QUERY_SCRIPT_PATH), *arguments])
    try:
        namespace: dict[str, object] = runpy.run_path(
            str(QUERY_SCRIPT_PATH), run_name="__main__"
        )
    except SystemExit as error:
        assert isinstance(error.code, int)
        return error.code, {}
    return 0, namespace


class FakeSyncNode:
    """Expose the synchronous node surface used for one explicit batch Read.

    Each instance retains its exact NodeId and delegates ``read_params`` to the
    owning fake client. This mirrors the narrow ``SyncNode`` behavior consumed
    by the production adapter without running an event loop or network server.
    """

    def __init__(self, owner: "FakeSyncUAClient", nodeid: ua.NodeId) -> None:
        """Bind one NodeId to its fake client state."""

        self.owner = owner
        self.nodeid = nodeid

    def read_params(self, parameters: ua.ReadParameters) -> list[ua.DataValue]:
        """Record and satisfy one ReadParameters request from fake values."""

        self.owner.read_calls += 1
        self.owner.read_parameters = parameters
        if self.owner.read_results_override is not None:
            return self.owner.read_results_override
        return [
            self.owner.values[item.NodeId.Identifier]
            for item in parameters.NodesToRead
        ]


class FakeSyncUAClient:
    """Model the narrow ``asyncua.sync.Client`` surface used by the adapter.

    Tests configure connection and namespace failures independently, record
    every lifecycle call, and return synchronous fake nodes for exact NodeIds.
    No background thread, socket, Value write, or Method call is created.
    """

    def __init__(
        self,
        *,
        values: dict[str, ua.DataValue],
        namespace_index: int = 7,
        connect_error: Exception | None = None,
        namespace_error: Exception | None = None,
    ) -> None:
        """Configure deterministic connection, namespace, and Value behavior."""

        self.values = values
        self.namespace_index = namespace_index
        self.connect_error = connect_error
        self.namespace_error = namespace_error
        self.url: str | None = None
        self.timeout: float | None = None
        self.connect_calls = 0
        self.disconnect_calls = 0
        self.namespace_uris: list[str] = []
        self.read_calls = 0
        self.read_parameters: ua.ReadParameters | None = None
        self.read_results_override: list[ua.DataValue] | None = None

    def connect(self) -> None:
        """Record a synchronous connection or raise the configured error."""

        self.connect_calls += 1
        if self.connect_error is not None:
            raise self.connect_error

    def disconnect(self) -> None:
        """Record synchronous cleanup."""

        self.disconnect_calls += 1

    def get_namespace_index(self, uri: str) -> int:
        """Resolve the configured namespace index or raise its fake error."""

        self.namespace_uris.append(uri)
        if self.namespace_error is not None:
            raise self.namespace_error
        return self.namespace_index

    def get_node(self, nodeid: ua.NodeId) -> FakeSyncNode:
        """Return a synchronous fake node for an exact NodeId."""

        return FakeSyncNode(self, nodeid)


def data_value(
    value: object,
    *,
    status: int = ua.StatusCodes.Good,
) -> ua.DataValue:
    """Build a timestamped DataValue with explicit quality for one test."""

    return ua.DataValue(
        Value=ua.Variant(value),
        StatusCode=ua.StatusCode(status),
        SourceTimestamp=datetime(2026, 8, 28, 1, 2, 3, tzinfo=UTC),
        ServerTimestamp=datetime(2026, 8, 28, 1, 2, 4, tzinfo=UTC),
    )


def good_values() -> dict[str, ua.DataValue]:
    """Return one complete valid response keyed by exact PVViewer identifier."""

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


def make_factory(fake: FakeSyncUAClient) -> Callable[..., FakeSyncUAClient]:
    """Return a constructor seam that records synchronous Client arguments."""

    def factory(*, url: str, timeout: float) -> FakeSyncUAClient:
        """Return the supplied fake after recording endpoint options."""

        fake.url = url
        fake.timeout = timeout
        return fake

    return factory


def test_default_client_factory_is_asyncua_sync_wrapper() -> None:
    """Keep the production adapter on asyncua's public synchronous wrapper."""

    assert hicube_neo_client.Client is SyncClient


def test_exact_pvviewer_node_mapping_is_source_specific() -> None:
    """Protect every exact source identifier from accidental genericization."""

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
    """Resolve the URI each session and preserve the single quality-aware Read."""

    fake = FakeSyncUAClient(values=good_values(), namespace_index=7)
    observed_at = datetime(2026, 8, 28, 4, 5, 6, tzinfo=UTC)
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=4.5,
        client_factory=make_factory(fake),
        clock=lambda: observed_at,
    )

    client.connect()
    sample = client.read_sample()

    assert fake.url == "opc.tcp://192.0.2.1:4840"
    assert fake.timeout == 4.5
    assert fake.namespace_uris == [PVVIEWER_NAMESPACE_URI]
    assert fake.read_calls == 1
    assert fake.read_parameters is not None
    assert fake.read_parameters.MaxAge == 0
    assert fake.read_parameters.TimestampsToReturn == ua.TimestampsToReturn.Both
    assert {
        item.NodeId.NamespaceIndex for item in fake.read_parameters.NodesToRead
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


@pytest.mark.parametrize(
    ("host", "port", "endpoint"),
    [
        ("192.0.2.1", 3020, "opc.tcp://192.0.2.1:3020"),
        ("hicube-neo.local", 4840, "opc.tcp://hicube-neo.local:4840"),
        ("2001:db8::1", 3020, "opc.tcp://[2001:db8::1]:3020"),
    ],
)
def test_client_builds_endpoint_with_configured_port(
    host: str,
    port: int,
    endpoint: str,
) -> None:
    """Build endpoints from hostname, IPv4, or IPv6 plus a separate port."""

    client = HiCubeNeoClient(
        host=host,
        port=port,
        timeout_s=5,
    )

    assert client.endpoint == endpoint


def test_bad_required_node_fails_the_snapshot() -> None:
    """Reject a required Value with BadNodeIdUnknown quality."""

    values = good_values()
    values["P1_355_Serial No"] = data_value(
        None,
        status=ua.StatusCodes.BadNodeIdUnknown,
    )
    fake = FakeSyncUAClient(values=values)
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )
    client.connect()

    with pytest.raises(HiCubeNeoReadError, match="serial_number"):
        client.read_sample()


def test_missing_optional_node_is_omitted() -> None:
    """Represent an absent optional node as None without rejecting the sample."""

    values = good_values()
    values["P1_310_DrvCurrent"] = data_value(
        None,
        status=ua.StatusCodes.BadNodeIdUnknown,
    )
    fake = FakeSyncUAClient(values=values)
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )
    client.connect()

    assert client.read_sample().p1_drive_current_a is None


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
    """Accept a Good null only for telemetry declared optional."""

    values = good_values()
    values[identifier] = data_value(None)
    fake = FakeSyncUAClient(values=values)
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )
    client.connect()

    if required:
        with pytest.raises(HiCubeNeoReadError, match=attribute):
            client.read_sample()
    else:
        assert getattr(client.read_sample(), attribute) is None


@pytest.mark.parametrize(
    "status",
    [ua.StatusCodes.BadNoCommunication, ua.StatusCodes.UncertainLastUsableValue],
)
def test_unexpected_non_good_optional_node_still_fails(status: int) -> None:
    """Reject unexpected Bad or Uncertain quality on optional telemetry."""

    values = good_values()
    values["P1_310_DrvCurrent"] = data_value(None, status=status)
    fake = FakeSyncUAClient(values=values)
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )
    client.connect()

    with pytest.raises(HiCubeNeoReadError, match="p1_drive_current_a"):
        client.read_sample()


def test_partial_connect_failure_is_cleaned_up_and_close_is_idempotent() -> None:
    """Disconnect a partially constructed wrapper and avoid duplicate cleanup."""

    fake = FakeSyncUAClient(
        values=good_values(),
        connect_error=OSError("offline"),
    )
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )

    with pytest.raises(OSError, match="offline"):
        client.connect()
    assert fake.disconnect_calls == 1
    assert client.is_connected is False

    client.close()
    assert fake.disconnect_calls == 1


def test_namespace_failure_is_cleaned_up() -> None:
    """Release the wrapper when the expected PVViewer namespace is absent."""

    fake = FakeSyncUAClient(
        values=good_values(),
        namespace_error=ValueError("namespace missing"),
    )
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )

    with pytest.raises(ValueError, match="namespace missing"):
        client.connect()
    assert fake.disconnect_calls == 1
    assert client.is_connected is False


def test_read_requires_connection_and_rejects_result_count_mismatch() -> None:
    """Reject disconnected reads and incomplete batch responses."""

    fake = FakeSyncUAClient(values=good_values())
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )
    with pytest.raises(HiCubeNeoReadError, match="not connected"):
        client.read_sample()

    client.connect()
    fake.read_results_override = [data_value(1)]
    with pytest.raises(HiCubeNeoReadError, match="number of DataValues"):
        client.read_sample()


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
    """Reject malformed device values before they reach record mapping."""

    values = good_values()
    values[identifier] = data_value(value)
    fake = FakeSyncUAClient(values=values)
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
    )
    client.connect()

    with pytest.raises(HiCubeNeoReadError, match=message):
        client.read_sample()


def test_clock_is_normalized_to_utc_and_close_is_idempotent() -> None:
    """Normalize an aware collector clock and disconnect exactly once."""

    fake = FakeSyncUAClient(values=good_values())
    client = HiCubeNeoClient(
        host="192.0.2.1",
        timeout_s=5,
        client_factory=make_factory(fake),
        clock=lambda: datetime.fromisoformat("2026-08-28T02:00:00-05:00"),
    )
    client.connect()

    sample = client.read_sample()
    client.close()
    client.close()

    assert sample.observed_at == datetime(2026, 8, 28, 7, tzinfo=UTC)
    assert fake.disconnect_calls == 1


def test_discovery_lists_open_port_candidates_and_verifies_hicube() -> None:
    """Keep bounded discovery ordered while retaining unverified open ports."""

    verified = FakeSyncUAClient(values=good_values())
    other_opcua = FakeSyncUAClient(
        values=good_values(),
        namespace_error=ValueError("PVViewer namespace missing"),
    )
    clients = {
        "192.0.2.1": verified,
        "192.0.2.2": other_opcua,
    }
    probed: list[tuple[str, int, float]] = []

    def tcp_probe(ip_address: str, port: int, timeout_s: float) -> bool:
        """Record each TCP probe and expose only configured fake clients."""

        probed.append((ip_address, port, timeout_s))
        return ip_address in clients

    def client_factory(*, url: str, timeout: float) -> FakeSyncUAClient:
        """Select a fake synchronous client from the requested endpoint."""

        ip_address = url.removeprefix("opc.tcp://").rsplit(":", 1)[0]
        client = clients[ip_address]
        client.url = url
        client.timeout = timeout
        return client

    candidates = HiCubeNeoClient.discover_devices(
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
    assert all(probe_port == 3020 for _, probe_port, _ in probed)


def test_query_device_is_a_direct_sequential_script() -> None:
    """Keep the CLI free of orchestration functions, classes, and a main guard."""

    source = QUERY_SCRIPT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert not any(
        isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        for node in ast.walk(tree)
    )
    assert "if __name__" not in source


def test_query_device_json_uses_library_discovery(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep the JSON CLI as a thin wrapper around synchronous discovery."""

    def fake_discover(
        cls: type[HiCubeNeoClient],
        network: str,
        **options: object,
    ) -> list[HiCubeNeoCandidate]:
        """Return one deterministic verified candidate to the CLI."""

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

    exit_code, _namespace = run_query_script(
        monkeypatch,
        ["192.0.2.1/32", "--port", "3020", "--json"],
    )

    assert exit_code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["port"] == 3020
    assert report["candidate_count"] == 1
    assert report["verified_hicube_neo_count"] == 1
    assert report["devices"][0]["serial_number"] == "SN123456"


def test_query_device_without_network_prints_full_help(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Show actionable discovery help instead of failing silently."""

    exit_code, _namespace = run_query_script(monkeypatch, [])

    assert exit_code == 2
    output = capsys.readouterr().out
    assert "Scan an explicit IP network" in output
    assert "uv run python query_device.py 192.168.50.0/24" in output
    assert "uv run python query_device.py 192.168.50.31/32" in output
    assert "never inferred or scanned automatically" in output


def test_query_device_human_output_preserves_candidate_details(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Retain verified identity and unverified warning details in text output."""

    def fake_discover(
        cls: type[HiCubeNeoClient],
        network: str,
        **options: object,
    ) -> list[HiCubeNeoCandidate]:
        assert cls is HiCubeNeoClient
        assert network == "192.0.2.0/30"
        assert options == {"port": 4840, "timeout_s": 2.0, "concurrency": 32}
        return [
            HiCubeNeoCandidate(
                ip_address="192.0.2.1",
                endpoint="opc.tcp://192.0.2.1:4840",
                verified=True,
                serial_number="SN123456",
            ),
            HiCubeNeoCandidate(
                ip_address="192.0.2.2",
                endpoint="opc.tcp://192.0.2.2:4840",
                verified=False,
                error="PVViewer namespace missing",
            ),
        ]

    monkeypatch.setattr(
        HiCubeNeoClient,
        "discover_devices",
        classmethod(fake_discover),
    )

    exit_code, _namespace = run_query_script(monkeypatch, ["192.0.2.0/30"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "verified 1 HiCube Neo candidate(s)" in output
    assert "P1 serial number: SN123456" in output
    assert "Warning: PVViewer namespace missing" in output


def test_query_device_exits_one_when_no_candidate_is_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve the process status used to distinguish an unsuccessful scan."""

    def fake_discover(
        cls: type[HiCubeNeoClient],
        _network: str,
        **_options: object,
    ) -> list[HiCubeNeoCandidate]:
        assert cls is HiCubeNeoClient
        return []

    monkeypatch.setattr(
        HiCubeNeoClient,
        "discover_devices",
        classmethod(fake_discover),
    )

    exit_code, _namespace = run_query_script(monkeypatch, ["192.0.2.1/32"])

    assert exit_code == 1


@pytest.mark.parametrize(
    ("arguments", "error_fragment"),
    [
        (["not-a-network"], "argument network:"),
        (["10.0.0.0/8"], "argument network: network may contain"),
        (["192.0.2.1/32", "--port", "0"], "--port must be between"),
        (["192.0.2.1/32", "--timeout-s", "0"], "--timeout-s must be positive"),
        (["192.0.2.1/32", "--timeout-s", "nan"], "--timeout-s must be positive"),
        (["192.0.2.1/32", "--timeout-s", "inf"], "--timeout-s must be positive"),
        (
            ["192.0.2.1/32", "--concurrency", "0"],
            "--concurrency must be positive",
        ),
    ],
)
def test_query_device_rejects_invalid_scope_before_discovery(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    error_fragment: str,
) -> None:
    """Validate scan scope and numeric options without opening the network."""

    def fail_discover(
        cls: type[HiCubeNeoClient],
        _network: str,
        **_options: object,
    ) -> list[HiCubeNeoCandidate]:
        assert cls is HiCubeNeoClient
        raise AssertionError("invalid CLI input reached discovery")

    monkeypatch.setattr(
        HiCubeNeoClient,
        "discover_devices",
        classmethod(fail_discover),
    )

    exit_code, _namespace = run_query_script(monkeypatch, arguments)

    assert exit_code == 2
    assert error_fragment in capsys.readouterr().err


def test_query_device_keyboard_interrupt_exits_130(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Translate an interrupted scan into the conventional process exit status."""

    def interrupted_discover(
        cls: type[HiCubeNeoClient],
        _network: str,
        **_options: object,
    ) -> list[HiCubeNeoCandidate]:
        assert cls is HiCubeNeoClient
        raise KeyboardInterrupt

    monkeypatch.setattr(
        HiCubeNeoClient,
        "discover_devices",
        classmethod(interrupted_discover),
    )

    exit_code, _namespace = run_query_script(monkeypatch, ["192.0.2.1/32"])

    assert exit_code == 130
