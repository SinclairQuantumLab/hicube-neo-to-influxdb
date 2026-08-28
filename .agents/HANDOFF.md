# hicube-neo-to-influxdb Agent Handoff

## Takeover contract

This repository is at a **plan-review gate**. The next agent must not implement
the HiCube Neo adapter, choose an InfluxDB schema, write to the OPC UA server,
or upload to InfluxDB until it has presented a concrete plan and the user has
explicitly approved it.

Read-only repository inspection, offline tests, and read-only OPC UA browsing
are allowed when needed to prepare that plan. Never call OPC UA Methods or
write Values: the live server exposes control-capable writable nodes.

## User's objective and chosen scope

Build a Sinclair-style Python snapshot relay for the **Pfeiffer HiCube Neo
lineup**, named `hicube-neo-to-influxdb`. Do not claim generic Pfeiffer,
PVViewer, pumping-station, or OPC 40223 support from the evidence currently
available.

The known live target is:

```text
opc.tcp://192.168.50.31:4840
```

The target was powered and reachable on 2026-08-27. Treat that as historical
evidence unless connectivity is checked again.

## Authoritative project location

```text
C:\Users\Joon\Projects\hicube-neo-to-influxdb
```

The previous directory
`C:\Users\Joon\Projects\opcua-pumpingstation-to-influxdb` is empty but could
not be removed while the original Codex task held it open. It contains no
project files and is not the working directory to use.

This directory is currently **not a Git repository**. There is no commit
history or Git diff to use as provenance. Do not initialize Git or add a remote
unless the user asks.

## Work completed so far

1. A self-contained async snapshot-relay scaffold exists for Python 3.11, `uv`,
   InfluxDB, tests, startup wrappers, and Supervisor templates.
2. `discover_opcua.py` was built and tested as a read-only OPC UA discovery
   utility. It does not write Values or call Methods.
3. A live read-only discovery was performed against `192.168.50.31` and saved
   locally at
   `.agents/evidence/hicube-neo-192.168.50.31-2026-08-27.json`.
4. The project/task/folder identity was changed from
   `opcua-pumpingstation-to-influxdb` to `hicube-neo-to-influxdb`. Package,
   documentation, source tag text, lockfile, and Supervisor path/name strings
   were updated. No HiCube adapter or final InfluxDB mapping was implemented
   during that rename.
5. The moved Windows virtual environment was recreated with `uv`; the current
   environment is usable from the authoritative project path.

## Live finding: not OPC 40223

The tested server is `PVViewer OPC UA Server` 2.136.0. Its namespace array
contained only:

```text
http://opcfoundation.org/UA/
urn:pvviewer:NodeOPCUA-Server
```

The OPC 40223 Pumps, Machinery, and DI namespaces were absent. No standard
`PumpType`, `Machines` organization, vendor custom type under `Types`, or Pumps
profile declaration was found. The full Objects traversal captured 994 nodes
without truncation and exposed flat vendor groups `SYS`, `P1`, `P1C1`, `P2`,
and `G1`.

Observed component identifiers and candidate telemetry:

- `P1`: `TC 80`; parameters include error code 303, actual speed 309, drive
  current 310, drive voltage 313, drive power 316, pump-bottom temperature 330,
  operating hours 311, and pump cycles 319.
- `P2`: `MVP030`; analogous parameters include 303, 309, 310, 313, 316, 330,
  and 311.
- `G1`: `PKR 2x1 (CC)`; `G1_pressure` reported valid `mbar` engineering units.
- `P1C1`: parameter 728, fan-on temperature.

Do not yet encode `P1` as “turbo pump” or `P2` as “backing pump” without
confirming the station configuration or manuals. That interpretation is likely
but remains a hypothesis.

For the detailed protocol record and evidence limits, read:

1. `.agents/PROTOCOL.md`
2. `.agents/VALIDATION.md`
3. the local JSON capture only when node-level details are required

The JSON can contain device identity and network details. Keep it local and do
not paste or commit it wholesale.

## Deliberately unfinished boundaries

- `opc_ua_pumping_station_client.py` is a scaffold. `connect()` does not open an
  OPC UA session and `read_sample()` raises `NotImplementedError`.
- `SourceSample` contains only placeholder `device_id` and `value` fields.
- `main.py::build_influx_record()` still emits the placeholder field
  `Value[unit]` and the template measurement remains `OPCUAPumpingStation`.
- No field/tag/measurement schema has been approved.
- No timestamp policy has been approved.
- No current `--once --dry-run` can complete through the real source adapter.
- No InfluxDB credentials were loaded and no InfluxDB write was attempted.
- No signed/encrypted OPC UA session or production Supervisor deployment was
  tested.

The legacy filename/class names `opc_ua_pumping_station_client.py` and
`OPCUAPumpingStationClient` were intentionally left for the plan review rather
than renamed speculatively.

## Decisions the plan must put before the user

1. Initial telemetry field set: which P1/P2/G1 status, error, speed, electrical,
   temperature, lifetime, and pressure values are needed.
2. Point granularity: one station-wide point, one point per component, or sparse
   points per source timestamp.
3. InfluxDB names: measurement, tags, fields, units, and compatibility policy.
4. Timestamp policy: individual OPC UA `SourceTimestamp`, one collector
   timestamp per snapshot, or a documented hybrid. One live check found mixed
   SourceTimestamps and a server clock offset of approximately `-14.149 s`.
5. Component identity: whether to expose stable PVViewer group IDs (`P1`, `P2`,
   `G1`) alone or add confirmed semantic roles/models.
6. OPC UA security and identity: anonymous factory access versus a managed
   signed/encrypted endpoint for deployment.
7. Failure/staleness behavior for missing nodes, bad OPC UA status codes, stale
   timestamps, and optional components across the HiCube Neo lineup.

## Required first deliverable from the next agent

Prepare a plan only. It should include:

1. Evidence review and any remaining read-only discovery needed.
2. Proposed normalized sample model and exact InfluxDB schema options, with
   tradeoffs visible to the user.
3. URI-based namespace and explicit NodeId mapping strategy for PVViewer.
4. Offline characterization tests before adapter changes.
5. Implementation sequence for connection lifecycle, reads, status/timestamp
   handling, reconnect, and cleanup.
6. Validation ladder: offline tests, authorized live read-only dry-run, optional
   InfluxDB test write, then deployment.
7. Explicit pause points requiring user approval.

Wait for approval after presenting that plan. Do not treat this handoff's
candidate fields as an approved schema.

## Startup checklist

From `C:\Users\Joon\Projects\hicube-neo-to-influxdb`:

```text
uv sync
uv run pytest -q
uv run ruff check .
```

Then read, in order:

1. `AGENTS.md`
2. this file
3. `.agents/PROTOCOL.md`
4. `.agents/VALIDATION.md`
5. `README.md`
6. `opc_ua_pumping_station_client.py`
7. `main.py`
8. `discover_opcua.py` only as needed

Last verified offline state on 2026-08-27:

- `uv run pytest -q`: **8 passed**
- `uv run ruff check .`: **all checks passed**

## Copy/paste takeover prompt

```text
Take over C:\Users\Joon\Projects\hicube-neo-to-influxdb. Read AGENTS.md and
.agents/HANDOFF.md first, followed by the protocol and validation notes they
reference. This is at a plan-review gate: do not implement code, choose the
InfluxDB schema, write to the OPC UA server, or upload data yet. Verify the
documented repository state with offline/read-only checks, then present a
concrete phased implementation plan with schema and timestamp decisions for my
review. Wait for my explicit approval before changing implementation files.
```
