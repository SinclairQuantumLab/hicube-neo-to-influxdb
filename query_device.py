"""Discover and list HiCube Neo candidates on an explicit IP network.

Supply either a CIDR network to scan or one address with a /32 suffix. Port 4840
is the default; use `--port` for another OPC UA port. Run
`uv run python query_device.py --help` for commands and option details.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import sys
from dataclasses import asdict
from datetime import UTC, datetime

from hicube_neo_client import OPC_UA_PORT, HiCubeNeoCandidate, HiCubeNeoClient


def print_result(
    network: str,
    port: int,
    candidates: list[HiCubeNeoCandidate],
) -> None:
    """Print a human-readable summary of open and verified candidates."""

    verified_count = sum(candidate.verified for candidate in candidates)
    print(
        f"Found {len(candidates)} host(s) with TCP/{port} open in {network}; "
        f"verified {verified_count} HiCube Neo candidate(s)."
    )
    for index, candidate in enumerate(candidates, start=1):
        print()
        print(f"[{index}] {candidate.ip_address}")
        print(f"  Endpoint: {candidate.endpoint}")
        print(f"  Verified HiCube Neo: {'yes' if candidate.verified else 'no'}")
        if candidate.serial_number is not None:
            print(f"  P1 serial number: {candidate.serial_number}")
        if candidate.error is not None:
            print(f"  Warning: {candidate.error}")


async def async_main(args: argparse.Namespace) -> int:
    """Run one read-only scan and report whether a HiCube Neo was verified."""

    candidates = await HiCubeNeoClient.discover_devices(
        args.network,
        port=args.port,
        timeout_s=args.timeout_s,
        concurrency=args.concurrency,
    )
    if args.json:
        report = {
            "observed_at": datetime.now(UTC).isoformat(),
            "network": args.network,
            "port": args.port,
            "candidate_count": len(candidates),
            "verified_hicube_neo_count": sum(
                candidate.verified for candidate in candidates
            ),
            "devices": [asdict(candidate) for candidate in candidates],
        }
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print_result(args.network, args.port, candidates)
    return 0 if any(candidate.verified for candidate in candidates) else 1


def network_argument(value: str) -> str:
    """Validate and normalize an explicit, bounded IP network argument."""

    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    if network.num_addresses > 4098:
        raise argparse.ArgumentTypeError("network may contain at most 4096 hosts")
    return str(network)


def build_parser() -> argparse.ArgumentParser:
    """Build the discovery CLI with safe-scope guidance and examples."""

    parser = argparse.ArgumentParser(
        description=(
            "Scan an explicit IP network and OPC UA port, then verify HiCube Neo "
            "candidates using read-only OPC UA requests."
        ),
        epilog=(
            "examples:\n"
            "  uv run python query_device.py 192.168.50.0/24\n"
            "  uv run python query_device.py 192.168.50.31/32\n"
            "  uv run python query_device.py 192.168.50.0/24 --port 3020\n"
            "\n"
            "The network is never inferred or scanned automatically."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "network",
        type=network_argument,
        help="CIDR network or one address with /32",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=OPC_UA_PORT,
        help=f"OPC UA TCP port to probe (default: {OPC_UA_PORT})",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=2.0,
        help="timeout for each TCP and OPC UA operation (default: 2)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=32,
        help="maximum simultaneous host probes (default: 32)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print a machine-readable JSON report",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run discovery; show full help when none are given."""

    parser = build_parser()
    arguments = sys.argv[1:] if argv is None else argv
    if not arguments:
        parser.print_help()
        return 2
    args = parser.parse_args(arguments)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.timeout_s <= 0:
        parser.error("--timeout-s must be positive")
    if args.concurrency <= 0:
        parser.error("--concurrency must be positive")
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
