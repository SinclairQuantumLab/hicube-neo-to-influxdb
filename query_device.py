"""Discover and list HiCube Neo candidates on an explicit IP network.

Supply either a CIDR network to scan or one address with a /32 suffix. Port 4840
is the default; use ``--port`` for another OPC UA port. The scan only performs
the read-only discovery implemented by ``HiCubeNeoClient.discover_devices()``.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import sys
from dataclasses import asdict
from datetime import UTC, datetime

from hicube_neo_client import OPC_UA_PORT, HiCubeNeoClient

# >>>>> command line and scan controls >>>>>

PARSER = argparse.ArgumentParser(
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
PARSER.add_argument(
    "network",
    help="CIDR network or one address with /32",
)
PARSER.add_argument(
    "--port",
    type=int,
    default=OPC_UA_PORT,
    help=f"OPC UA TCP port to probe (default: {OPC_UA_PORT})",
)
PARSER.add_argument(
    "--timeout-s",
    type=float,
    default=2.0,
    help="timeout for each TCP and OPC UA operation (default: 2)",
)
PARSER.add_argument(
    "--concurrency",
    type=int,
    default=32,
    help="maximum simultaneous host probes (default: 32)",
)
PARSER.add_argument(
    "--json",
    action="store_true",
    help="print a machine-readable JSON report",
)

# With no scan target, show the scoped examples instead of only a missing-argument
# error. The operator must always choose the network explicitly.
if len(sys.argv) == 1:
    PARSER.print_help()
    raise SystemExit(2)

ARGS = PARSER.parse_args()

# <<<<< command line and scan controls <<<<<


# >>>>> validate and normalize the explicit scan scope >>>>>

try:
    # Normalize host bits so reporting and the client use one canonical network.
    NETWORK_OBJECT = ipaddress.ip_network(ARGS.network, strict=False)
except ValueError as error:
    PARSER.error(f"argument network: {error}")
if NETWORK_OBJECT.num_addresses > 4098:
    PARSER.error("argument network: network may contain at most 4096 hosts")
NETWORK = str(NETWORK_OBJECT)

if not 1 <= ARGS.port <= 65535:
    PARSER.error("--port must be between 1 and 65535")
if not math.isfinite(ARGS.timeout_s) or ARGS.timeout_s <= 0:
    PARSER.error("--timeout-s must be positive")
if ARGS.concurrency <= 0:
    PARSER.error("--concurrency must be positive")

# <<<<< validate and normalize the explicit scan scope <<<<<


# >>>>> read-only discovery and operator reporting >>>>>

try:
    # Socket probing and OPC UA verification remain inside the read-only client.
    # This script only validates scan controls and formats the returned candidates.
    CANDIDATES = HiCubeNeoClient.discover_devices(
        NETWORK,
        port=ARGS.port,
        timeout_s=ARGS.timeout_s,
        concurrency=ARGS.concurrency,
    )
    VERIFIED_COUNT = sum(candidate.verified for candidate in CANDIDATES)
    if ARGS.json:
        REPORT = {
            "observed_at": datetime.now(UTC).isoformat(),
            "network": NETWORK,
            "port": ARGS.port,
            "candidate_count": len(CANDIDATES),
            "verified_hicube_neo_count": VERIFIED_COUNT,
            "devices": [asdict(candidate) for candidate in CANDIDATES],
        }
        print(json.dumps(REPORT, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            f"Found {len(CANDIDATES)} host(s) with TCP/{ARGS.port} open in {NETWORK}; "
            f"verified {VERIFIED_COUNT} HiCube Neo candidate(s)."
        )
        for INDEX, CANDIDATE in enumerate(CANDIDATES, start=1):
            print()
            print(f"[{INDEX}] {CANDIDATE.ip_address}")
            print(f"  Endpoint: {CANDIDATE.endpoint}")
            print(f"  Verified HiCube Neo: {'yes' if CANDIDATE.verified else 'no'}")
            if CANDIDATE.serial_number is not None:
                print(f"  P1 serial number: {CANDIDATE.serial_number}")
            if CANDIDATE.error is not None:
                print(f"  Warning: {CANDIDATE.error}")

    # A completed scan with no verified device is distinct from a scan error.
    if VERIFIED_COUNT == 0:
        raise SystemExit(1)
except KeyboardInterrupt:
    raise SystemExit(130) from None

# <<<<< read-only discovery and operator reporting <<<<<
