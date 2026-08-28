"""Read-only async snapshot client for the Pfeiffer HiCube Neo PVViewer model."""

from __future__ import annotations

import asyncio
import ipaddress
import math
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from asyncua import Client, ua

PVVIEWER_NAMESPACE_URI = "urn:pvviewer:NodeOPCUA-Server"
OPC_UA_PORT = 4840


class HiCubeNeoReadError(RuntimeError):
    """Raised when a HiCube Neo snapshot cannot be normalized safely."""


@dataclass(frozen=True)
class HiCubeNeoCandidate:
    """One host with an open OPC UA port and its HiCube compatibility result."""

    ip_address: str
    endpoint: str
    verified: bool
    serial_number: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class TelemetryNode:
    """One exact read-only PVViewer node and its normalized value contract."""

    attribute: str
    identifier: str
    kind: Literal["float", "int", "str"]
    required: bool = False
    decimal_places: int | None = None


TELEMETRY_NODES = (
    TelemetryNode("serial_number", "P1_355_Serial No", "str", required=True),
    TelemetryNode("p1_error_code", "P1_303_Error code", "str"),
    TelemetryNode("p1_actual_speed_hz", "P1_309_ActualSpd", "float", required=True),
    TelemetryNode(
        "p1_drive_current_a",
        "P1_310_DrvCurrent",
        "float",
        decimal_places=2,
    ),
    TelemetryNode("p1_pump_operating_hours_h", "P1_311_OpHrsPump", "float"),
    TelemetryNode(
        "p1_drive_voltage_v",
        "P1_313_DrvVoltage",
        "float",
        decimal_places=2,
    ),
    TelemetryNode("p1_drive_power_w", "P1_316_DrvPower", "float"),
    TelemetryNode("p1_pump_cycles", "P1_319_PumpCycles", "int"),
    TelemetryNode(
        "p1_pump_bottom_temperature_deg_c",
        "P1_330_TempPmpBot",
        "float",
    ),
    TelemetryNode("p2_error_code", "P2_303_Error code", "str"),
    TelemetryNode("p2_actual_speed_hz", "P2_309_ActualSpd", "float", required=True),
    TelemetryNode(
        "p2_drive_current_a",
        "P2_310_DrvCurrent",
        "float",
        decimal_places=2,
    ),
    TelemetryNode("p2_pump_operating_hours_h", "P2_311_OpHrsPump", "float"),
    TelemetryNode(
        "p2_drive_voltage_v",
        "P2_313_DrvVoltage",
        "float",
        decimal_places=2,
    ),
    TelemetryNode("p2_drive_power_w", "P2_316_DrvPower", "float"),
    TelemetryNode("p2_pump_temperature_deg_c", "P2_330_TempPump", "float"),
    TelemetryNode("g1_pressure_mbar", "G1_pressure", "float", required=True),
)


@dataclass(frozen=True)
class HiCubeNeoSample:
    """One normalized station snapshot using a collector UTC timestamp."""

    observed_at: datetime
    serial_number: str
    p1_error_code: str | None = None
    p1_actual_speed_hz: float | None = None
    p1_drive_current_a: float | None = None
    p1_pump_operating_hours_h: float | None = None
    p1_drive_voltage_v: float | None = None
    p1_drive_power_w: float | None = None
    p1_pump_cycles: int | None = None
    p1_pump_bottom_temperature_deg_c: float | None = None
    p2_error_code: str | None = None
    p2_actual_speed_hz: float | None = None
    p2_drive_current_a: float | None = None
    p2_pump_operating_hours_h: float | None = None
    p2_drive_voltage_v: float | None = None
    p2_drive_power_w: float | None = None
    p2_pump_temperature_deg_c: float | None = None
    g1_pressure_mbar: float | None = None


def _normalize_number(value: Any, *, attribute: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HiCubeNeoReadError(f"{attribute} is not numeric")
    number = float(value)
    if not math.isfinite(number):
        raise HiCubeNeoReadError(f"{attribute} is not finite")
    return number


def _normalize_integer(value: Any, *, attribute: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HiCubeNeoReadError(f"{attribute} is not numeric")
    number = float(value)
    if not math.isfinite(number) or not number.is_integer():
        raise HiCubeNeoReadError(f"{attribute} is not an integral value")
    return int(number)


def _normalize_string(value: Any, *, attribute: str) -> str:
    if not isinstance(value, str):
        raise HiCubeNeoReadError(f"{attribute} is not a string")
    return value


def _clean_serial_number(value: str) -> str:
    serial_number = value.strip()
    if not serial_number:
        raise HiCubeNeoReadError("serial_number is empty")
    return serial_number


def _normalize_value(node: TelemetryNode, data_value: ua.DataValue) -> Any:
    status = data_value.StatusCode
    if not status.is_good():
        if not node.required and status.value == ua.StatusCodes.BadNodeIdUnknown:
            return None
        raise HiCubeNeoReadError(f"{node.attribute} status is {status.name}")

    variant = data_value.Value
    value = None if variant is None else variant.Value
    if value is None:
        if not node.required:
            return None
        raise HiCubeNeoReadError(f"{node.attribute} has no value")

    if node.kind == "float":
        number = _normalize_number(value, attribute=node.attribute)
        if node.decimal_places is not None:
            return round(number, node.decimal_places)
        return number
    if node.kind == "int":
        return _normalize_integer(value, attribute=node.attribute)
    return _normalize_string(value, attribute=node.attribute)


async def _tcp_port_is_open(ip_address: str, port: int, timeout_s: float) -> bool:
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(ip_address, port),
            timeout=timeout_s,
        )
    except (OSError, TimeoutError):
        return False
    writer.close()
    with suppress(Exception):
        await writer.wait_closed()
    return True


def _validate_port(port: int) -> int:
    if (
        isinstance(port, bool)
        or not isinstance(port, int)
        or not 1 <= port <= 65535
    ):
        raise ValueError("port must be an integer between 1 and 65535")
    return port


class HiCubeNeoClient:
    """Own one read-only HiCube Neo OPC UA session and normalize snapshots."""

    def __init__(
        self,
        *,
        ip_address: str,
        timeout_s: float,
        port: int = OPC_UA_PORT,
        client_factory: Callable[..., Any] = Client,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        host = f"[{ip_address}]" if ":" in ip_address else ip_address
        self.port = _validate_port(port)
        self.endpoint = f"opc.tcp://{host}:{self.port}"
        self.timeout_s = timeout_s
        self._client_factory = client_factory
        self._clock = clock or (lambda: datetime.now(UTC))
        self._client: Any | None = None
        self._nodes: list[Any] = []

    @property
    def is_connected(self) -> bool:
        return self._client is not None

    @classmethod
    async def discover_devices(
        cls,
        network: str,
        *,
        port: int = OPC_UA_PORT,
        timeout_s: float = 2.0,
        concurrency: int = 32,
        max_hosts: int = 4096,
        tcp_probe: Callable[[str, int, float], Awaitable[bool]] = _tcp_port_is_open,
        client_factory: Callable[..., Any] = Client,
    ) -> list[HiCubeNeoCandidate]:
        """Scan one explicit IP network and port, then verify OPC UA candidates."""

        port = _validate_port(port)
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        if concurrency <= 0:
            raise ValueError("concurrency must be positive")
        parsed_network = ipaddress.ip_network(network, strict=False)
        if parsed_network.num_addresses > max_hosts + 2:
            raise ValueError(f"network contains more than {max_hosts} host addresses")
        addresses = [str(address) for address in parsed_network.hosts()]
        if len(addresses) > max_hosts:
            raise ValueError(f"network contains more than {max_hosts} host addresses")

        semaphore = asyncio.Semaphore(concurrency)

        async def probe(ip_address: str) -> HiCubeNeoCandidate | None:
            async with semaphore:
                if not await tcp_probe(ip_address, port, timeout_s):
                    return None
                client = cls(
                    ip_address=ip_address,
                    port=port,
                    timeout_s=timeout_s,
                    client_factory=client_factory,
                )
                try:
                    await client.connect()
                    serial_number = await client.read_serial_number()
                    return HiCubeNeoCandidate(
                        ip_address=ip_address,
                        endpoint=client.endpoint,
                        verified=True,
                        serial_number=serial_number,
                    )
                except Exception as error:
                    return HiCubeNeoCandidate(
                        ip_address=ip_address,
                        endpoint=client.endpoint,
                        verified=False,
                        error=f"{type(error).__name__}: {error}",
                    )
                finally:
                    with suppress(Exception):
                        await client.close()

        results = await asyncio.gather(*(probe(address) for address in addresses))
        return [candidate for candidate in results if candidate is not None]

    async def connect(self) -> None:
        """Open a session and resolve the PVViewer namespace by URI."""

        if self._client is not None:
            return
        client = self._client_factory(
            url=self.endpoint,
            timeout=self.timeout_s,
            auto_reconnect=False,
        )
        try:
            await client.connect()
            namespace_index = await client.get_namespace_index(
                PVVIEWER_NAMESPACE_URI
            )
            node_ids = [
                ua.StringNodeId(node.identifier, namespace_index)
                for node in TELEMETRY_NODES
            ]
        except BaseException:
            with suppress(Exception):
                await client.disconnect()
            raise
        self._client = client
        self._nodes = node_ids

    async def read_sample(self) -> HiCubeNeoSample:
        """Read all configured Values in one service call; never write or call Methods."""

        if self._client is None:
            raise HiCubeNeoReadError("HiCube Neo client is not connected")
        parameters = ua.ReadParameters(
            MaxAge=0,
            TimestampsToReturn=ua.TimestampsToReturn.Both,
            NodesToRead=[
                ua.ReadValueId(
                    NodeId=node_id,
                    AttributeId=ua.AttributeIds.Value,
                )
                for node_id in self._nodes
            ],
        )
        data_values = await self._client.uaclient.read(parameters)
        if len(data_values) != len(TELEMETRY_NODES):
            raise HiCubeNeoReadError(
                "snapshot returned an unexpected number of DataValues"
            )

        values = {
            node.attribute: _normalize_value(node, data_value)
            for node, data_value in zip(TELEMETRY_NODES, data_values, strict=True)
        }
        values["serial_number"] = _clean_serial_number(values["serial_number"])
        observed_at = self._clock()
        if observed_at.utcoffset() is None:
            raise HiCubeNeoReadError("collector clock returned a naive timestamp")
        return HiCubeNeoSample(
            observed_at=observed_at.astimezone(UTC),
            **values,
        )

    async def read_serial_number(self) -> str:
        """Read the P1/TC 80 drive serial used to verify a discovery candidate."""

        if self._client is None:
            raise HiCubeNeoReadError("HiCube Neo client is not connected")
        parameters = ua.ReadParameters(
            MaxAge=0,
            TimestampsToReturn=ua.TimestampsToReturn.Neither,
            NodesToRead=[
                ua.ReadValueId(
                    NodeId=self._nodes[0],
                    AttributeId=ua.AttributeIds.Value,
                )
            ],
        )
        data_values = await self._client.uaclient.read(parameters)
        if len(data_values) != 1:
            raise HiCubeNeoReadError("serial read returned an unexpected result count")
        value = _normalize_value(TELEMETRY_NODES[0], data_values[0])
        return _clean_serial_number(value)

    async def close(self) -> None:
        """Close the OPC UA session idempotently."""

        client = self._client
        self._client = None
        self._nodes = []
        if client is not None:
            await client.disconnect()
