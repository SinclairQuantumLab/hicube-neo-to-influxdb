# HiCube Neo Validation

## 2026-08-27 live HiCube Neo investigation

Environment: Windows collector host on the same reachable network as the powered
HiCube Neo. Authentication was Anonymous. No write or method call was issued.

Command:

```text
uv run python discover_opcua.py opc.tcp://192.168.50.31:4840 \
  --timeout-s 10 --max-depth 12 --max-nodes 20000 \
  --output .agents/evidence/hicube-neo-192.168.50.31-2026-08-27.json
```

Result:

- Connected successfully and captured 994 `Objects` hierarchy nodes.
- Tree was not truncated.
- OPC 40223 evidence grade: `not_detected`.
- Exactly two namespace URIs; Pumps, Machinery, and DI were absent.
- Exact PumpType instances: 0.
- Local evidence file is intentionally ignored by Git.

Additional read-only checks:

- Traversed 2,442 nodes below `Types`; zero PVViewer custom type nodes found.
- Read selected component identity, current telemetry, datatype, source/server
  timestamps, AccessLevel/UserAccessLevel, unit child, MinimumSamplingInterval,
  and Historizing attributes.
- Polled P1 speed, P2 speed, and G1 pressure once per second for 21 reads. P2
  speed changed between 29 and 30 while retaining Good status; constant values
  did not receive artificial new SourceTimestamps.
- Compared `ServerStatus.CurrentTime` with the collector midpoint and measured
  server clock offset `-14.149 s`.

## 2026-08-27 offline checks

- `uv run pytest -q`: 8 passed.
- `uv run ruff check .`: all checks passed.
- `uv run python discover_opcua.py --help`: exited 0 and displayed the expected
  endpoint, timeout, depth, node-limit, and output options.
- `audit_relay.py TARGET --strict`: expected nonzero result. It detected the
  deliberate unimplemented source-adapter placeholder. It also did not recognize
  the generated per-platform Supervisor templates as a Supervisor configuration.
  All other scaffold structure, CLI, recovery, credential, schema-boundary,
  lifecycle, and startup-wrapper checks passed.

## Not yet validated

- No OPC value writes or Methods were tested; this is intentional safety scope.
- No signed/encrypted session was established.
- No InfluxDB upload was attempted.

## 2026-08-28 implementation and current validation

The generic source placeholder was replaced by `hicube_neo_client.py`, and
`main.py` now emits the documented `HiCubeNeo` station-wide schema.

Offline checks after implementation:

- `uv run --no-sync pytest -q`: **44 passed**.
- `uv run --no-sync ruff check .`: **all checks passed**.
- `audit_relay.py TARGET --strict`: exited 0 with every structural signal at
  PASS and the schema-compatibility reminder at INFO.
- `uv lock --check`: passed.
- `uv run --no-sync python discover_opcua.py --help`: exited 0.
- `Startup.ps1` parsed without PowerShell syntax errors. `Startup_bash` passed
  `bash -n` using Git for Windows Bash; this avoids treating the unavailable WSL
  service as a script failure.
- The Windows program template was parsed by the actual
  `supervisor-win==4.7.0` configuration parser. It resolved the expected program
  and project directory, `autostart=false`, `autorestart=unexpected`, and the
  `conf.d\..\logs` stdout/stderr paths without starting a process. The first
  parse also confirmed that Supervisor rejects a missing log directory.
- After adding the private credential repository as a submodule, the explicit
  relay test files still reported **44 passed**; Ruff with `imaq-secret`
  excluded, the strict relay audit (which excludes that directory itself), and
  `uv lock --check` all passed again.
- After the user-approved minimal-settings migration and removal of the
  discovery utility, the two remaining test files reported **38 passed**. Ruff,
  the strict relay audit, and `uv lock --check` all passed. Settings now contain
  only `ip_address` and `interval_s`.
- After adding the replacement thin network-discovery CLI, the two test files
  reported **40 passed**. Ruff, the strict relay audit, and `uv lock --check`
  passed, and `query_device.py --help` exited 0.
- After removing the reconnect delay and restoring `timeout_s` as the third
  deployer setting, the two test files reported **41 passed** and Ruff passed.
  Source recovery now closes and reconnects immediately before its one retry.
  The strict relay audit exited 1 solely because its generic policy requires a
  reconnect-delay setting; every other signal passed. This is an intentional,
  user-approved device-specific exception rather than an unresolved finding.
- After the skill's user-manual requirements were updated, `README.md` was
  reconciled against the current CLI, three-setting template, discovery tool,
  schema, timestamp and recovery semantics, startup wrappers, Supervisor
  templates and logs, and current live-validation boundary. All README checks
  in the updated strict audit pass. The audit still exits 1 only for the same
  intentional absence of `reconnect_delay_s`; **41 tests**, Ruff,
  `uv lock --check`, and `git diff --check` pass.
- After the skill changed to require a comprehensive Sinclair-family survey,
  all nine accessible public relay repositories were inventoried on their
  default branches: `iqair-to-influxdb` (single-device BLE snapshot),
  `koheron_ctl-to-influxdb` (multi-device serial snapshot),
  `multivisor-to-influxdb` (HTTP process-state snapshot),
  `LFI3751-to-influxdb` (single TCP controller),
  `ULE-Ion-pump-to-influxdb` (single Ethernet controller),
  `nut-to-influxdb` (NUT/UPS snapshot), `dataq-to-influxdb` (stream),
  `sensorpush-to-influxdb` (history/cursor/backfill), and
  `pico-tc08-to-influxdb` (device-specific snapshot and local logging). Their
  README, repository tree, available `AGENTS.md`, metadata, settings,
  deployment artifacts, runtime/test surface, branches, and Git history were
  reviewed. No non-default remote work was present; LFI uses `master` and the
  others use `main`.
- That survey treated IQAir as the closest current operator-flow example and
  Pico/NUT as evidence for retaining source-specific field instructions. The
  shorter LFI/ULE/DATAQ documentation was not treated as a preferred terse
  template. Source-specific SensorPush backfill, Koheron contention, Pico local
  logging, and multivisor Grafana-alert examples were not transplanted.
- The current `supervisor-windows` and `supervisor-linux` repositories were
  reviewed in addition to the relay family. They supersede the archived
  `supervisor-setting` paths used by the earlier draft. The app templates now
  target `$HOME/Projects/supervisor/conf.d`, use the corresponding
  `Startup.ps1` or `Startup_bash`, keep `autostart=false`, and rotate logs under
  the Supervisor checkout. The duplicate obsolete `supervisor/SUPERVISOR.md`
  was removed after its user-relevant content was corrected and retained in
  the self-contained README.
- The revised README contains the user-facing introduction, requirements,
  first safe dry-run, discovery, three-setting guide, run modes, acquisition and
  recovery behavior, exact InfluxDB schema, current Supervisor setup,
  troubleshooting, and validation boundary. Contributor architecture and test
  commands were removed rather than retaining an unnecessary Developer's note.
  It documents the current template values (`interval_s = 1`, `timeout_s = 1`)
  separately from the live values used on 2026-08-28 (`30` and `10`).
- Post-documentation checks: `uv run --no-sync pytest -q` reported **41
  passed**; Ruff, `uv lock --check`, `query_device.py --help`, and
  `git diff --check` passed. Both Supervisor templates parsed as INI with the
  expected program section. Every README check in the updated strict audit
  passed; its only WARN remains the intentional user-approved absence of
  `reconnect_delay_s`.
- Static placeholder/safety search found no obsolete adapter, placeholder
  field, runtime OPC UA Value write, or Method-call path. The remaining
  `NotImplementedError` text is the intentional Windows signal-handler fallback
  catch in `main.py`.
- After documenting the test-module boundaries and the public lifecycle in
  `main.py`, the discovery CLI now prints complete scoped-scan help and examples
  when no network is supplied. Its new offline regression test brought the
  suite to **42 passed**; Ruff and `git diff --check` also passed.
- After restoring the user's `ip_address = "IP[:PORT]"` template, settings
  parsing, endpoint construction, and discovery were extended to carry an
  optional validated port while retaining 4840 as the default. IPv4, bare IPv6,
  bracketed IPv6 with a port, invalid ports, custom-port endpoint construction,
  custom-port probing, and `query_device.py --port` are covered offline. The
  suite reported **51 passed**; Ruff, `uv lock --check`, and the discovery help
  check passed. The strict audit still reports only the intentional
  `reconnect_delay_s` warning.
- The known device and authorized InfluxDB validation used the default port
  4840. No live HiCube Neo was tested on a nondefault port, so custom-port
  support is current offline evidence only.

Current live read-only check:

```text
uv run --no-sync python main.py --settings settings.toml --once --dry-run
```

- Connected successfully to the known HiCube Neo through Anonymous and
  SecurityPolicy None.
- Resolved the PVViewer namespace URI and read all 17 mapped Values in one Read
  service.
- Produced one `HiCubeNeo` record with `source` and device-read `Serial number`
  tags, all documented fields, and a collector UTC timestamp. The serial value
  was redacted from the recorded validation output.
- Dry-run did not open the auth file, construct an InfluxDB client, or upload
  data.
- The first live attempt established that P1 pump cycles arrive as an integral
  floating-point value. The adapter now validates integrality and normalizes it
  to the documented integer field type; offline tests were rerun before the
  successful second live attempt.
- A final live dry-run after source normalization changes also succeeded. P1/P2
  drive current and voltage now use their documented two-decimal resolution
  instead of exposing binary Float representation noise; pressure precision is
  preserved.
- A final live dry-run after the recovery and repository-simplification changes
  also exited 0 and produced the same documented 16-field contract.
- A current live dry-run after adding the credential submodule also exited 0
  and produced all 16 documented fields without loading the auth file or
  uploading a point.
- A final live dry-run after the minimal-settings migration read the required
  nonempty P1 serial number and all 16 telemetry fields in one batch. It exited
  0 without opening the auth file or uploading a point.
- A final live dry-run using the restored `settings.timeout_s` also exited 0 and
  produced the complete record without opening the auth file or uploading a
  point.
- Immediately before the authorized upload, another current dry-run exited 0
  and produced the same 16-field record. Its serial value was redacted from the
  validation output.
- No OPC UA Value write or Method call was issued.

Current authorized InfluxDB upload and query-back check:

```text
uv run --no-sync python main.py --settings settings.toml --once
```

- After reviewing the current dry-run, the user explicitly authorized one
  upload containing the device-read serial tag and current telemetry.
- The upload command was invoked once and reported one uploaded snapshot. No
  ambiguous write was retried.
- A query limited to the recorded upload window
  `[2026-08-28T17:17:35.9106636Z, 2026-08-28T17:18:11.0117706Z)` returned one
  point time: `2026-08-28T17:17:45.247358Z`.
- The queried point had measurement `HiCubeNeo`, `source=HiCube Neo`, one
  consistent nonempty `Serial number` tag, and exactly the 16 documented
  fields. The serial value was not printed or recorded.
- Query-back types matched the contract: both error-code fields were strings,
  `P1 Pump Cycles` was an integer, and the other 13 fields were floats.
- No OPC UA Value write or Method call was issued. Supervisor was not enabled
  or started.

Current live read-only discovery check:

```text
uv run --no-sync python query_device.py 192.168.50.31/32
```

- Found TCP/4840 open at the known address.
- Resolved the PVViewer namespace and read a nonempty P1 serial number.
- Reported one verified HiCube Neo candidate and exited 0. The serial value was
  redacted from the recorded validation output.
- The actual subnet mask was not established, so no broader CIDR scan was run.
- No telemetry Value, writable Value, or Method was requested.

## 2026-08-28 synchronous-wrapper branch validation

The completed asynchronous implementation was committed on `main` as
`983ebec`, then branch `sync-asyncua-wrapper` was created from that exact
baseline. Application acquisition, discovery, InfluxDB writing, scheduling,
signals, and cleanup were reimplemented synchronously. The device adapter uses
`asyncua.sync.Client`; no application coroutine or `asyncio` import remains.

Current offline checks on the synchronous branch:

- `uv run --no-sync pytest -q`: **53 passed**.
- `uv run --no-sync ruff check . --exclude imaq-secret`: **all checks passed**.
- `audit_relay.py TARGET --strict`: exited 1 solely because its generic recovery
  policy warns about the intentional user-approved absence of
  `reconnect_delay_s`. Every structure, interface, schema, lifecycle, README,
  docstring, typing, and reusable-class documentation check passed.
- Static search found no `async def`, `await`, `asyncio`, or asynchronous
  `asyncua.Client` import in project Python files.
- Characterization tests retain the exact measurement, tags, 16 field names and
  types, collector UTC timestamp, three-setting contract, CLI, one immediate
  reconnect/retry, cumulative failure threshold, monotonic no-overlap schedule,
  cleanup order, dry-run isolation, custom-port handling, and ordered bounded
  discovery behavior.

Current live read-only checks on the synchronous branch:

- `uv run --no-sync python main.py --settings settings.toml --once --dry-run`
  exited 0, read all 17 mapped Values in one synchronous Read service, and
  produced the documented two tags and 16 fields. The serial was verified but
  is not reproduced in this validation record. No auth file was opened and no
  InfluxDB point was uploaded.
- `uv run --no-sync python query_device.py 192.168.50.31/32` exited 0 and
  verified the known device through the PVViewer namespace and P1/TC 80 serial
  read. No broader subnet was scanned.
- The server revised asyncua's requested OPC UA session lifetime upward and the
  library logged that negotiation. This session-lifetime notice is separate
  from `settings.timeout_s`, which still bounds connection and request I/O.
- No OPC UA Value write or Method call was issued in either check.

Still not validated as of 2026-08-28:

- The user initialized this workspace as a local Git repository on `main` and
  created its first commit. The private `SinclairQuantumLab/imaq-secret`
  repository is now present as the `imaq-secret` submodule, and the existence of
  `imaq-secret/auth.toml` was confirmed without opening or printing it. No
  parent remote is configured, and the expected
  `SinclairQuantumLab/hicube-neo-to-influxdb` GitHub repository does not exist.
- No signed/encrypted OPC UA session was established.
- `supervisord` is not installed or on PATH. A zero-length
  `supervisorctl.exe` launcher exists under the user-local bin directory, but
  `uv tool list` reports no installed tools, so it is not treated as a working
  Supervisor installation. Supervisor was not enabled against the live project.
  Both supplied templates intentionally keep `autostart=false` pending separate
  activation approval.
