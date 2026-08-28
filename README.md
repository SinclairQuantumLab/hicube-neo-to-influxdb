# hicube-neo-to-influxdb

A small async snapshot relay that reads a Pfeiffer HiCube Neo through its
PVViewer OPC UA server and writes one station-wide point to InfluxDB for
Grafana.

## Status

The source adapter and station-wide record mapping are implemented. A current
read-only `--once --dry-run` succeeded against the known HiCube Neo on
2026-08-28. No OPC UA Value write, Method call, or InfluxDB upload has been
performed.

The tested server is vendor-specific PVViewer, not OPC 40223. Runtime support is
limited to the exact P1/P2/G1 model described in `.agents/PROTOCOL.md`; this
repository does not claim generic Pfeiffer or PVViewer support.

## Runtime boundary

- `hicube_neo_client.py` owns the OPC UA session, namespace URI resolution,
  exact read-only NodeIds, one batch Read, quality checks, and the flat
  `HiCubeNeoSample`.
- `main.py` owns settings, polling, one reconnect/retry, lifetime failures,
  InfluxDB names, CLI behavior, signals, and cleanup.
- `discover_opcua.py` is a read-only investigation tool and is not imported by
  the relay.

The adapter never browses by fuzzy name during runtime. On every connection it
resolves `urn:pvviewer:NodeOPCUA-Server` to the current namespace index and
builds exact string NodeIds. It requests all Values in one OPC UA Read service
with source and server timestamps. It contains no write or Method-call path.

## InfluxDB schema

The documented measurement is configurable and defaults to `HiCubeNeo`.

Tags:

| Tag | Value |
| --- | --- |
| `source` | `HiCube Neo` |
| `Device ID` | `[source].device_identifier` |

Fields:

| Field | Type |
| --- | --- |
| `P1 Error Code` | string |
| `P1 Actual Speed[Hz]` | float |
| `P1 Drive Current[A]` | float |
| `P1 Pump Operating Hours[h]` | float |
| `P1 Drive Voltage[V]` | float |
| `P1 Drive Power[W]` | float |
| `P1 Pump Cycles` | integer |
| `P1 Pump Bottom Temperature[degC]` | float |
| `P2 Error Code` | string |
| `P2 Actual Speed[Hz]` | float |
| `P2 Drive Current[A]` | float |
| `P2 Pump Operating Hours[h]` | float |
| `P2 Drive Voltage[V]` | float |
| `P2 Drive Power[W]` | float |
| `P2 Pump Temperature[degC]` | float |
| `G1 Pressure[mbar]` | float |

The point time is an aware collector UTC timestamp taken immediately after the
batch Read. Individual PVViewer Values have mixed source timestamps, so no
single node's SourceTimestamp is presented as the timestamp of the whole
snapshot. Bad or malformed core P1/P2 speed or G1 pressure data fails the
snapshot. Missing optional fields are omitted; other bad quality still fails
loudly.

P1 and P2 remain stable vendor group IDs. The relay does not encode speculative
"turbo pump" or "backing pump" roles. P1C1 fan configuration and uncharacterized
P1/P2 status nodes are deliberately outside the initial schema.

## Setup

1. Copy `settings.toml.template` to ignored `settings.toml` and set the OPC UA
   endpoint and a stable, non-secret device identifier.
2. For an authorized Sinclair deployment, add the private `imaq-secret`
   repository at `imaq-secret`; never copy credentials into this repository.
3. Prepare dependencies once with `uv sync --locked`.

The factory-access path uses Anonymous with SecurityPolicy None. The collector
does not put credentials in the endpoint URL. A signed/encrypted deployment has
not yet been validated.

## Run

```text
uv run python main.py --settings settings.toml --once --dry-run
uv run python main.py --settings settings.toml --once
uv run python main.py --settings settings.toml
```

Dry-run exercises the real OPC UA connection and record conversion but does not
open the auth file, construct an InfluxDB client, or write a point.

## Validate and deploy

```text
uv run pytest -q
uv run ruff check .
uv run python C:\Users\imaq\Projects\Sinclair-Agent-Skills\skills\to-influxdb-development\scripts\audit_relay.py . --strict
```

Before service deployment, run one current real dry-run and then one separately
authorized upload. The startup wrappers execute the prepared `.venv`
interpreter directly and never resolve dependencies during a Supervisor
restart. Both Supervisor templates ship with `autostart=false`; create the log
directory required by the selected template and change that setting only after
the upload has been validated and service activation is separately authorized.
See the [Supervisor deployment runbook](supervisor/SUPERVISOR.md) for the exact
Windows and Linux preparation sequence.
