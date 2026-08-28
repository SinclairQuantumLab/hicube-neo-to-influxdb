"""Read-only async snapshot client for the Pfeiffer HiCube Neo PVViewer model."""

from __future__ import annotations

import math
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from asyncua import Client, ua

PVVIEWER_NAMESPACE_URI = "urn:pvviewer:NodeOPCUA-Server"


class HiCubeNeoReadError(RuntimeError):
    """Raised when a HiCube Neo snapshot cannot be normalized safely."""


@dataclass(frozen=True)
class TelemetryNode:
    """One exact read-only PVViewer node and its normalized value contract."""

    attribute: str
    identifier: str
    kind: Literal["float", "int", "str"]
    required: bool = False
    decimal_places: int | None = None


TELEMETRY_NODES = (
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
    device_id: str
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


class HiCubeNeoClient:
    """Own one read-only HiCube Neo OPC UA session and normalize snapshots."""

    def __init__(
        self,
        *,
        endpoint: str,
        device_id: str,
        timeout_s: float,
        client_factory: Callable[..., Any] = Client,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.device_id = device_id
        self.timeout_s = timeout_s
        self._client_factory = client_factory
        self._clock = clock or (lambda: datetime.now(UTC))
        self._client: Any | None = None
        self._nodes: list[Any] = []

    @property
    def is_connected(self) -> bool:
        return self._client is not None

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
        observed_at = self._clock()
        if observed_at.utcoffset() is None:
            raise HiCubeNeoReadError("collector clock returned a naive timestamp")
        return HiCubeNeoSample(
            observed_at=observed_at.astimezone(UTC),
            device_id=self.device_id,
            **values,
        )

    async def close(self) -> None:
        """Close the OPC UA session idempotently."""

        client = self._client
        self._client = None
        self._nodes = []
        if client is not None:
            await client.disconnect()
