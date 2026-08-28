"""Read-only OPC UA address-space probe with an OPC 40223 evidence check.

This utility deliberately does not write values, call methods, or create
subscriptions.  Its result can identify a plausible OPC 40223 implementation,
but it is not a replacement for the OPC Foundation compliance test process.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from asyncua import Client, Node, ua

PUMPS_NAMESPACE_URI = "http://opcfoundation.org/UA/Pumps/"
MACHINERY_NAMESPACE_URI = "http://opcfoundation.org/UA/Machinery/"
DI_NAMESPACE_URI = "http://opcfoundation.org/UA/DI/"

PUMP_TYPE_NUMERIC_ID = 1052
MACHINES_NUMERIC_ID = 1001

PUMP_BASE_PROFILE_URI = "http://opcfoundation.org/UA-Profile/Pumps/Server/Base"
PUMP_ADVANCED_PROFILE_URI = "http://opcfoundation.org/UA-Profile/Pumps/Server/Advanced"
BASE_REQUIRED_PROFILE_URIS = frozenset(
    {
        "http://opcfoundation.org/UA-Profile/Server/EmbeddedUA2017",
        "http://opcfoundation.org/UA-Profile/Server/DataAccess",
        "http://opcfoundation.org/UA-Profile/Server/ComplexTypes2017",
        "http://opcfoundation.org/UA-Profile/Server/AggregateSubscription",
        (
            "http://opcfoundation.org/UA-Profile/Machinery/Server/"
            "MachineIdentificationWritable"
        ),
    }
)
MANDATORY_IDENTIFICATION_NAMES = (
    "ProductInstanceUri",
    "Manufacturer",
    "SerialNumber",
    "DeviceClass",
)


@dataclass(frozen=True)
class IdentificationCheck:
    """Presence and readability evidence without retaining identity values."""

    present: bool
    readable: bool
    nonempty: bool
    expected_value: bool | None = None


@dataclass(frozen=True)
class PumpEvidence:
    """Structural evidence for one exact PumpType instance."""

    path: str
    node_id: str
    under_machines: bool
    identification_present: bool
    identification: dict[str, IdentificationCheck]

    @property
    def mandatory_identification_complete(self) -> bool:
        if not self.identification_present:
            return False
        for name in MANDATORY_IDENTIFICATION_NAMES:
            check = self.identification.get(name)
            if check is None or not (
                check.present and check.readable and check.nonempty
            ):
                return False
            if name == "DeviceClass" and check.expected_value is not True:
                return False
        return True


@dataclass(frozen=True)
class TreeNode:
    """One hierarchically browsed address-space node."""

    depth: int
    path: str
    node_id: str
    browse_name: str
    node_class: str
    type_definition: str | None
    under_machines: bool


@dataclass(frozen=True)
class CheckResult:
    """A narrowly scoped, reproducible conformance observation."""

    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class ConformanceAssessment:
    """Evidence grade; never an assertion of certification."""

    grade: str
    summary: str
    checks: tuple[CheckResult, ...]
    certification_verified: bool = False


@dataclass(frozen=True)
class DiscoveryReport:
    """Serializable result from one live OPC UA session."""

    captured_at: str
    endpoint: str
    advertised_endpoints: tuple[dict[str, Any], ...]
    namespace_uris: tuple[str, ...]
    server_profile_uris: tuple[str, ...]
    pump_type_available: bool
    machines_object_available: bool
    pumps: tuple[PumpEvidence, ...]
    tree: tuple[TreeNode, ...]
    tree_truncated: bool
    warnings: tuple[str, ...]
    opc40223: ConformanceAssessment

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _pass_fail(condition: bool) -> str:
    return "pass" if condition else "fail"


def assess_opc40223(
    *,
    namespace_uris: list[str] | tuple[str, ...],
    server_profile_uris: list[str] | tuple[str, ...],
    pump_type_available: bool,
    machines_object_available: bool,
    pumps: list[PumpEvidence] | tuple[PumpEvidence, ...],
) -> ConformanceAssessment:
    """Grade inspectable OPC 40223 evidence without claiming certification."""

    namespaces = set(namespace_uris)
    profiles = set(server_profile_uris)
    pump_namespace = PUMPS_NAMESPACE_URI in namespaces
    dependencies_present = {DI_NAMESPACE_URI, MACHINERY_NAMESPACE_URI} <= namespaces
    pump_list = list(pumps)
    pumps_present = bool(pump_list)
    pumps_under_machines = pumps_present and all(
        pump.under_machines for pump in pump_list
    )
    identification_complete = pumps_present and all(
        pump.mandatory_identification_complete for pump in pump_list
    )
    declared_base = PUMP_BASE_PROFILE_URI in profiles
    declared_advanced = PUMP_ADVANCED_PROFILE_URI in profiles
    required_profiles = BASE_REQUIRED_PROFILE_URIS <= profiles

    checks = (
        CheckResult(
            "pumps_namespace",
            _pass_fail(pump_namespace),
            f"NamespaceArray contains {PUMPS_NAMESPACE_URI}",
        ),
        CheckResult(
            "required_namespaces",
            _pass_fail(dependencies_present),
            "NamespaceArray contains the DI and Machinery model URIs",
        ),
        CheckResult(
            "pump_type",
            _pass_fail(pump_type_available),
            "The standard Pumps ns=URI;i=1052 PumpType node is readable",
        ),
        CheckResult(
            "machines_object",
            _pass_fail(machines_object_available),
            "The standard Machinery ns=URI;i=1001 Machines object is readable",
        ),
        CheckResult(
            "pump_instances",
            _pass_fail(pumps_present),
            f"Found {len(pump_list)} exact PumpType instance(s)",
        ),
        CheckResult(
            "pumps_under_machines",
            _pass_fail(pumps_under_machines),
            "Every detected PumpType instance is organized below Machines",
        ),
        CheckResult(
            "mandatory_identification",
            _pass_fail(identification_complete),
            (
                "Every detected pump has readable, nonempty ProductInstanceUri, "
                "Manufacturer, SerialNumber, and DeviceClass='Pump'"
            ),
        ),
        CheckResult(
            "base_profile_declared",
            _pass_fail(declared_base or declared_advanced),
            "ServerProfileArray declares the Pumps Base or Advanced profile URI",
        ),
        CheckResult(
            "base_profile_dependencies_declared",
            _pass_fail(required_profiles),
            "ServerProfileArray declares every profile required by Pump Base",
        ),
        CheckResult(
            "certification",
            "unknown",
            "This read-only probe does not run OPC Foundation certification tests",
        ),
    )

    model_present = pump_namespace and dependencies_present and pump_type_available
    structural = (
        model_present
        and machines_object_available
        and pumps_under_machines
        and identification_complete
    )
    declared = structural and (declared_base or declared_advanced) and required_profiles

    if declared:
        grade = "declared_base_candidate"
        summary = (
            "The server declares the required profiles and passes this probe's "
            "OPC 40223 structural checks; certification remains unverified."
        )
    elif structural:
        grade = "structural_candidate"
        summary = (
            "The browsed model structurally resembles the OPC 40223 base model, "
            "but the complete profile declaration or behavioral evidence is absent."
        )
    elif model_present:
        grade = "incomplete_model"
        summary = (
            "The OPC 40223 namespace and PumpType exist, but required instance "
            "structure was not fully observed."
        )
    else:
        grade = "not_detected"
        summary = "No complete OPC 40223 information model was detected."

    return ConformanceAssessment(grade=grade, summary=summary, checks=checks)


def _identifier_text(identifier: Any) -> str:
    if isinstance(identifier, bool):
        return f"i={int(identifier)}"
    if isinstance(identifier, int):
        return f"i={identifier}"
    if isinstance(identifier, str):
        return f"s={identifier}"
    if isinstance(identifier, UUID):
        return f"g={identifier}"
    if isinstance(identifier, bytes):
        encoded = base64.b64encode(identifier).decode("ascii")
        return f"b={encoded}"
    return f"unknown={identifier!s}"


def stable_node_id(node_id: Any, namespace_uris: list[str] | tuple[str, ...]) -> str:
    """Render a NodeId with a namespace URI so server index ordering cannot leak in."""

    namespace_uri = getattr(node_id, "NamespaceUri", None)
    namespace_index = int(getattr(node_id, "NamespaceIndex", 0))
    if not namespace_uri and 0 <= namespace_index < len(namespace_uris):
        namespace_uri = namespace_uris[namespace_index]
    namespace_uri = namespace_uri or f"unresolved-index:{namespace_index}"
    return f"nsu={namespace_uri};{_identifier_text(node_id.Identifier)}"


def qualified_name_text(
    browse_name: ua.QualifiedName,
    namespace_uris: list[str] | tuple[str, ...],
) -> str:
    namespace_index = browse_name.NamespaceIndex
    namespace_uri = (
        namespace_uris[namespace_index]
        if 0 <= namespace_index < len(namespace_uris)
        else f"unresolved-index:{namespace_index}"
    )
    return f"{{{namespace_uri}}}{browse_name.Name}"


def _matches_numeric_node(node_id: Any, namespace_index: int, identifier: int) -> bool:
    return (
        int(getattr(node_id, "NamespaceIndex", -1)) == namespace_index
        and getattr(node_id, "Identifier", None) == identifier
    )


def _display_value(value: Any) -> str:
    if value is None:
        return ""
    text = getattr(value, "Text", None)
    return str(text if text is not None else value).strip()


async def _read_identification_check(
    node: Node,
    *,
    expect_pump: bool,
) -> IdentificationCheck:
    try:
        value = await node.read_value()
    except Exception:
        return IdentificationCheck(present=True, readable=False, nonempty=False)
    text = _display_value(value)
    return IdentificationCheck(
        present=True,
        readable=True,
        nonempty=bool(text),
        expected_value=(text == "Pump") if expect_pump else None,
    )


async def _inspect_pump(
    node: Node,
    *,
    path: str,
    under_machines: bool,
    node_id: str,
    namespace_uris: list[str],
) -> PumpEvidence:
    di_index = namespace_uris.index(DI_NAMESPACE_URI)
    identification_desc = None
    for desc in await node.get_children_descriptions():
        if (
            desc.BrowseName.Name == "Identification"
            and desc.BrowseName.NamespaceIndex == di_index
        ):
            identification_desc = desc
            break

    missing = IdentificationCheck(present=False, readable=False, nonempty=False)
    checks = {name: missing for name in MANDATORY_IDENTIFICATION_NAMES}
    if identification_desc is None:
        return PumpEvidence(path, node_id, under_machines, False, checks)

    identification_node = Node(node.session, identification_desc.NodeId)
    children = await identification_node.get_children_descriptions()
    by_name = {
        desc.BrowseName.Name: desc
        for desc in children
        if desc.BrowseName.NamespaceIndex == di_index
    }
    for name in MANDATORY_IDENTIFICATION_NAMES:
        desc = by_name.get(name)
        if desc is None:
            continue
        checks[name] = await _read_identification_check(
            Node(node.session, desc.NodeId),
            expect_pump=name == "DeviceClass",
        )
    return PumpEvidence(path, node_id, under_machines, True, checks)


async def _browse_tree(
    client: Client,
    *,
    namespace_uris: list[str],
    max_depth: int,
    max_nodes: int,
) -> tuple[list[TreeNode], list[PumpEvidence], bool]:
    pumps_index = namespace_uris.index(PUMPS_NAMESPACE_URI)
    machinery_index = namespace_uris.index(MACHINERY_NAMESPACE_URI)
    machines_id = ua.NodeId(MACHINES_NUMERIC_ID, machinery_index)
    visited: set[str] = set()
    tree: list[TreeNode] = []
    pumps: list[PumpEvidence] = []
    truncated = False

    async def visit(
        parent: Node,
        *,
        parent_path: str,
        depth: int,
        under_machines: bool,
    ) -> None:
        nonlocal truncated
        if depth > max_depth or truncated:
            return
        for desc in await parent.get_children_descriptions():
            if len(tree) >= max_nodes:
                truncated = True
                return
            child_id = stable_node_id(desc.NodeId, namespace_uris)
            if child_id in visited:
                continue
            visited.add(child_id)
            child_under_machines = under_machines or _matches_numeric_node(
                desc.NodeId, machinery_index, MACHINES_NUMERIC_ID
            )
            browse_name = qualified_name_text(desc.BrowseName, namespace_uris)
            path = f"{parent_path}/{browse_name}"
            type_definition = None
            if not desc.TypeDefinition.is_null():
                type_definition = stable_node_id(desc.TypeDefinition, namespace_uris)
            entry = TreeNode(
                depth=depth,
                path=path,
                node_id=child_id,
                browse_name=browse_name,
                node_class=desc.NodeClass.name,
                type_definition=type_definition,
                under_machines=child_under_machines,
            )
            tree.append(entry)
            child = Node(parent.session, desc.NodeId)
            if _matches_numeric_node(
                desc.TypeDefinition, pumps_index, PUMP_TYPE_NUMERIC_ID
            ):
                pumps.append(
                    await _inspect_pump(
                        child,
                        path=path,
                        under_machines=child_under_machines,
                        node_id=child_id,
                        namespace_uris=namespace_uris,
                    )
                )
            if depth < max_depth and desc.NodeClass in {
                ua.NodeClass.Object,
                ua.NodeClass.Variable,
                ua.NodeClass.Method,
                ua.NodeClass.View,
            }:
                await visit(
                    child,
                    parent_path=path,
                    depth=depth + 1,
                    under_machines=child_under_machines,
                )

    root_path = qualified_name_text(
        await client.nodes.objects.read_browse_name(), namespace_uris
    )
    if client.nodes.objects.nodeid == machines_id:
        raise AssertionError("Objects and Machines unexpectedly have the same NodeId")
    await visit(
        client.nodes.objects,
        parent_path=root_path,
        depth=1,
        under_machines=False,
    )
    return tree, pumps, truncated


async def _node_available(client: Client, node_id: ua.NodeId, name: str) -> bool:
    try:
        node = client.get_node(node_id)
        browse_name, node_class = await asyncio.gather(
            node.read_browse_name(), node.read_node_class()
        )
    except Exception:
        return False
    return browse_name.Name == name and node_class in {
        ua.NodeClass.Object,
        ua.NodeClass.ObjectType,
    }


def _endpoint_summary(endpoint: ua.EndpointDescription) -> dict[str, Any]:
    return {
        "endpoint_url": endpoint.EndpointUrl,
        "security_mode": endpoint.SecurityMode.name,
        "security_policy_uri": endpoint.SecurityPolicyUri,
        "user_token_types": [
            token.TokenType.name for token in endpoint.UserIdentityTokens
        ],
    }


async def discover(
    endpoint: str,
    *,
    timeout_s: float,
    max_depth: int,
    max_nodes: int,
) -> DiscoveryReport:
    """Connect anonymously and collect read-only model evidence."""

    warnings: list[str] = []
    endpoint_client = Client(url=endpoint, timeout=timeout_s)
    try:
        advertised_endpoints = tuple(
            _endpoint_summary(item)
            for item in await endpoint_client.connect_and_get_server_endpoints()
        )
    except Exception as error:
        warnings.append(
            "Endpoint discovery failed before session creation: "
            f"{type(error).__name__}: {error}"
        )
        advertised_endpoints = ()

    client = Client(url=endpoint, timeout=timeout_s)
    async with client:
        namespace_uris = list(await client.get_namespace_array())
        try:
            profile_values = await client.get_node(
                ua.ObjectIds.Server_ServerCapabilities_ServerProfileArray
            ).read_value()
            server_profiles = [str(value) for value in profile_values]
        except Exception as error:
            warnings.append(
                f"ServerProfileArray was not readable: {type(error).__name__}: {error}"
            )
            server_profiles = []

        pump_type_available = False
        machines_object_available = False
        tree: list[TreeNode] = []
        pumps: list[PumpEvidence] = []
        tree_truncated = False
        required_namespaces = {
            PUMPS_NAMESPACE_URI,
            MACHINERY_NAMESPACE_URI,
            DI_NAMESPACE_URI,
        }
        if required_namespaces <= set(namespace_uris):
            pumps_index = namespace_uris.index(PUMPS_NAMESPACE_URI)
            machinery_index = namespace_uris.index(MACHINERY_NAMESPACE_URI)
            pump_type_available, machines_object_available = await asyncio.gather(
                _node_available(
                    client,
                    ua.NodeId(PUMP_TYPE_NUMERIC_ID, pumps_index),
                    "PumpType",
                ),
                _node_available(
                    client,
                    ua.NodeId(MACHINES_NUMERIC_ID, machinery_index),
                    "Machines",
                ),
            )
            tree, pumps, tree_truncated = await _browse_tree(
                client,
                namespace_uris=namespace_uris,
                max_depth=max_depth,
                max_nodes=max_nodes,
            )
        else:
            missing_namespaces = sorted(required_namespaces - set(namespace_uris))
            warnings.append(
                "Skipped OPC 40223 typed traversal because required namespaces "
                f"are absent: {missing_namespaces!r}"
            )
            # A raw tree is still useful for identifying a vendor-specific model.
            # Supply temporary stand-in indexes only to the generic tree formatter.
            augmented = list(namespace_uris)
            augmented.extend(uri for uri in required_namespaces if uri not in augmented)
            tree, _, tree_truncated = await _browse_tree(
                client,
                namespace_uris=augmented,
                max_depth=max_depth,
                max_nodes=max_nodes,
            )

    assessment = assess_opc40223(
        namespace_uris=namespace_uris,
        server_profile_uris=server_profiles,
        pump_type_available=pump_type_available,
        machines_object_available=machines_object_available,
        pumps=pumps,
    )
    return DiscoveryReport(
        captured_at=datetime.now(UTC).isoformat(),
        endpoint=endpoint,
        advertised_endpoints=advertised_endpoints,
        namespace_uris=tuple(namespace_uris),
        server_profile_uris=tuple(server_profiles),
        pump_type_available=pump_type_available,
        machines_object_available=machines_object_available,
        pumps=tuple(pumps),
        tree=tuple(tree),
        tree_truncated=tree_truncated,
        warnings=tuple(warnings),
        opc40223=assessment,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only OPC UA namespace/tree probe with OPC 40223 evidence grading"
    )
    parser.add_argument("endpoint", help="for example opc.tcp://192.168.1.100:4840")
    parser.add_argument("--timeout-s", type=float, default=10.0)
    parser.add_argument("--max-depth", type=int, default=10)
    parser.add_argument("--max-nodes", type=int, default=10_000)
    parser.add_argument(
        "--output",
        type=Path,
        help="write the full JSON tree to this local path (review before sharing)",
    )
    return parser


def _validate_args(args: argparse.Namespace) -> None:
    if not args.endpoint.startswith("opc.tcp://"):
        raise ValueError("endpoint must start with opc.tcp://")
    if args.timeout_s <= 0:
        raise ValueError("--timeout-s must be positive")
    if args.max_depth <= 0:
        raise ValueError("--max-depth must be positive")
    if args.max_nodes <= 0:
        raise ValueError("--max-nodes must be positive")


def _print_summary(report: DiscoveryReport, output: Path | None) -> None:
    assessment = report.opc40223
    print(f"OPC 40223 evidence grade: {assessment.grade}")
    print(assessment.summary)
    print(f"Namespaces: {len(report.namespace_uris)}")
    print(f"Exact PumpType instances: {len(report.pumps)}")
    print(f"Address-space nodes captured: {len(report.tree)}")
    print(f"Tree truncated: {report.tree_truncated}")
    if report.warnings:
        print(f"Warnings: {len(report.warnings)}")
    print("Certification verified: false (read-only evidence probe only)")
    if output is not None:
        print(f"Full local report: {output.resolve()}")


async def _run(args: argparse.Namespace) -> int:
    _validate_args(args)
    report = await discover(
        args.endpoint,
        timeout_s=args.timeout_s,
        max_depth=args.max_depth,
        max_nodes=args.max_nodes,
    )
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    _print_summary(report, args.output)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except (OSError, TimeoutError, ValueError) as error:
        print(f"Discovery failed: {type(error).__name__}: {error}")
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
