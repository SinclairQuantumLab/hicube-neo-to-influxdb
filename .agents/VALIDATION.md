# HiCube Neo Validation

> **Chronology note:** This file preserves dated checkpoints. Statements such
> as "current" or "still" inside an earlier section describe that checkpoint
> and may be superseded. The final dated section is the current repository
> status.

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
  Both supplied Supervisor configurations intentionally keep `autostart=false`
  pending separate activation approval.

## 2026-08-28 README and deployment-file reconciliation

The canonical `to-influxdb-development` skill was current at commit `5dad1cd`.
Its comparison procedure was applied to all nine public Sinclair relays returned
by the current GitHub inventory: DATAQ, IQAir, Koheron CTL, LFI3751, multivisor,
NUT, Pico TC-08, SensorPush, and ULE ion pump. Their README files, top-level
layouts, project metadata, settings, Supervisor artifacts, applicable
`AGENTS.md` files, and Git/README histories were checked. All nine use a numbered
installation or setup sequence; the fuller small-relay manuals place usage in a
separate section, and most mention Supervisor only as a short optional setup
step. IQAir is the detailed Supervisor outlier. NUT and Pico remain appropriately
long because they document substantial host or native-driver setup.

The HiCube README now follows the simpler family shape:

- one short introduction and requirements section;
- a numbered installation sequence containing settings copy, optional discovery,
  and one short optional Supervisor registration step;
- an early, separate `Usage` section for dry-run, one authorized upload, and
  continuous operation;
- the fixed Grafana-visible schema and concise operational notes; and
- no duplicate quick start, configuration table, full Supervisor installation
  manual, or developer section.

The three settings are documented beside their values in
`settings.toml.template`. `supervisor/linux.conf.template` and
`supervisor/windows.conf.template` were renamed to ready-to-copy
`supervisor/hicube-neo-to-influxdb.linux.conf` and
`supervisor/hicube-neo-to-influxdb.windows.conf`; neither contains a deployer
placeholder, and both names match Supervisor's `conf.d/*.conf` include pattern.
Both retain `autostart=false`. `Startup_bash` was renamed to `Startup.sh`, and
the Linux configuration uses that filename. The wrappers still execute the
prepared `.venv` interpreter without dependency resolution.

`git submodule update --init --recursive` remains the documented recovery
command for an existing nonrecursive checkout. A read-only check confirmed that
`https://github.com/SinclairQuantumLab/hicube-neo-to-influxdb.git` is not hosted
and the local parent has no remote, so a runnable primary
`git clone --recurse-submodules ...` command remains blocked rather than being
documented with a placeholder or nonexistent URL.

Current offline checks after the documentation and packaging changes:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **53 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- Both Supervisor files loaded with `RawConfigParser` as the expected
  `[program:hicube-neo-to-influxdb]` section and resolved to the platform's
  existing startup wrapper.
- `main.py --help` and `query_device.py --help` exited 0; the documented
  discovery positional argument and relay flags match the CLIs.
- Git for Windows Bash `-n Startup.sh`: exited 0.
- `git diff --check`: passed.
- Static search found no current `Startup_bash`, `.conf.template`, or deployer
  placeholder in README or `supervisor/`.

The strict skill audit exits 1 on classified heuristic mismatches. It expects a
configurable reconnect delay, `.conf.template` naming, literal quick-start and
configuration/deployment headings, and a hosted recursive-clone URL. This relay
intentionally has immediate retry, ready-to-copy `.conf` files, and a concise
numbered Installation plus Usage flow at the user's direction; the clone URL is
externally blocked as noted above. Its structural, interface, schema, lifecycle,
CLI, Python documentation, and typing checks otherwise pass.

No live device read, InfluxDB upload, or Supervisor installation/activation was
performed for this documentation and packaging change.

## 2026-08-28 user-edit review and Torr schema migration

The user's current worktree changes were reviewed before further edits.

- `MEASUREMENT = "pfeiffer_hicube_neo"` was an intentional schema change but
  initially left two characterization tests and the README on `HiCubeNeo`.
- `interval_s = 1s` made `settings.toml.template` invalid TOML; the tracked
  value is now the numeric `1`, and a regression test parses the complete
  template and checks its three values.
- The proposed Supervisor names ended in `.conf.linux` and `.conf.windows`,
  which do not match the current Supervisor `conf.d/*.conf` include pattern.
  Moving the platform marker before the final extension preserves the user's
  descriptive filenames while making them directly loadable.

The device-facing contract remains unchanged: PVViewer `G1_pressure` is read
and normalized as `g1_pressure_mbar`. At the InfluxDB boundary, `main.py` now
converts it with `760 / 1013.25` and writes `G1 Pressure[Torr]`. Together with
the user's measurement edit, the current Grafana-visible schema is therefore
measurement `pfeiffer_hicube_neo` and pressure field `G1 Pressure[Torr]`.
Historical points under `HiCubeNeo` and `G1 Pressure[mbar]` are not renamed or
rewritten.

Current offline validation:

- The pre-reconciliation suite reported **2 failed, 51 passed**, both failures
  caused by the changed measurement and the old test expectation.
- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **55 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- `settings.toml.template` parsed as valid TOML with exactly `ip_address`,
  `interval_s`, and `timeout_s`.
- Both Supervisor files parsed with the expected program section and resolved
  to the platform's existing startup wrapper.
- Git for Windows Bash `-n Startup.sh` and `git diff --check` exited 0.
- The strict skill audit retains its previously classified heuristic warnings
  for the intentionally absent reconnect delay, ready-to-copy `.conf` naming,
  concise README headings, and unavailable hosted clone URL. Schema, CLI,
  lifecycle, documentation, and typing signals pass.

No live HiCube read, new-schema dry-run, InfluxDB upload/query, or Supervisor
activation was performed for this schema change. A current dry-run is the next
safe operational check; any upload still requires separate explicit approval.

## 2026-08-28 constant source-tag removal

At the user's explicit review, the constant `source=HiCube Neo` tag was removed
from the new `pfeiffer_hicube_neo` schema. The measurement already identifies
the device class, while the retained device-read `Serial number` tag identifies
the P1/TC 80 instance. This keeps the dedicated single-device schema minimal.

Historical `HiCubeNeo` points and their `source` tag are unchanged. A query that
filters the new measurement by `source` must be updated to use the measurement
and, when device identity matters, `Serial number`. The new measurement remains
unuploaded; this change has only offline validation so far.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **55 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- The strict skill audit reports the absent common `source` tag as informational.
  Its nonzero result comes from the intentional missing reconnect delay and
  pre-existing README checkout/startup/Supervisor warnings.

No live HiCube read, InfluxDB upload/query, or Supervisor action was performed.

## 2026-08-28 numbered installation correction

The current default branches of all nine accessible Sinclair relays were
rechecked directly: DATAQ, IQAir, Koheron CTL, LFI3751, multivisor, NUT, Pico
TC-08, SensorPush, and ULE ion pump. Eight place `git clone` in a numbered
installation/setup sequence; the modern credential-submodule examples use
`git clone --recurse-submodules`. Pico retains its older separate credential
clone workflow and is not the applicable pattern here.

The README now follows the requested operator flow: a numbered `Installation`
section begins with the recursive clone, continues through `uv sync` and local
settings, and ends with short optional discovery and Supervisor registration
steps. `Usage` follows as a separate section. The former long discovery,
configuration, and Supervisor instructions were removed; the two ready-to-copy
Supervisor filenames and both current startup wrappers are named directly.

The intended clone URL is
`https://github.com/SinclairQuantumLab/hicube-neo-to-influxdb.git`. A read-only
`git ls-remote` check currently reports that repository as not found, and this
local repository has no configured remote. Publishing the repository remains
an external prerequisite for that fresh-clone command to succeed.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **55 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- The strict audit now passes the recursive-clone, submodule-recovery, startup
  wrapper, and Supervisor-filename checks. It still exits 1 for the intentional
  absent reconnect delay and two README heading heuristics. Manual review
  confirms that the numbered `Installation` leads directly to the first dry-run
  under `Usage`, and that settings, operation, schema, optional deployment, and
  troubleshooting are all present without restoring the removed long sections.

No live device read, InfluxDB upload/query, Supervisor action, remote creation,
or Git push was performed.

## 2026-08-28 host and optional-port settings migration

At the user's direction, the combined `ip_address = "IP[:PORT]"` setting was
replaced by required `host` and optional integer `port` settings. `port` defaults
to 4840 when omitted. `host` accepts a hostname, IPv4 literal, or bare IPv6
literal and rejects schemes, brackets, and embedded ports. Endpoint construction
brackets IPv6 only at the OPC UA boundary.

`AppSettings` and `HiCubeNeoClient` now carry `host` and `port` explicitly. The
network-discovery model retains `ip_address` because its CIDR scan results are
actual IP addresses. The ignored deployment `settings.toml` was migrated without
changing its target and loaded successfully with the default port; no device
connection was opened during that check.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **61 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- The strict audit retains the intentional reconnect-delay warning and the two
  previously classified README heading heuristics. Structure, interfaces,
  lifecycle, documentation, typing, startup, and Supervisor signals pass.
- `git diff --check`: passed.

No live HiCube read, InfluxDB upload/query, or Supervisor action was performed.

## 2026-08-28 direct sequential-script refactor

The current default branches of all ten accessible Sinclair relays were
rechecked, including the newly available `seas-pump-to-influxdb` at `c300aca`.
Its `e72fdea` and `e2e94a9` changes were the primary implementation reference:
they replaced application orchestration helpers and `main()` with a direct
top-level settings, connection, polling, upload, recovery, and cleanup flow.
The other family repositories confirm that direct module-level orchestration is
the dominant shape; IQAir remains the source-driven async/class-heavy outlier.

At the user's direction, `main.py` is now a 242-line sequential script rather
than a 594-line application framework. It has no function, class, `main()`
wrapper, main guard, protocol abstraction, writer abstraction, settings class,
configuration loader, record builder, or async code. Timestamped logging moved
to the same small `supervisor/supervisor_helper.py` boundary used by the closest
recent reference. Trusted local TOML values are read directly, deliberately
removing the former application-level host, settings-key, and number-validation
layer; the source client's protocol-boundary port validation remains.

The refactor preserves measurement `pfeiffer_hicube_neo`, the single `Serial
number` tag, all 16 fields and types, mbar-to-Torr conversion, collector UTC
timestamp, synchronous InfluxDB write, optional-field omission, CLI, dry-run
credential isolation, one immediate reconnect/read retry, cumulative third-
failure exit, monotonic cycle-start schedule, signal stop request, and resource
cleanup. The user-selected concise upload log remains unchanged.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **40 passed**. The lower
  count reflects deletion of tests for removed classes and validation helpers;
  direct-script tests now execute the production file through `runpy` and cover
  the preserved contracts above.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- `main.py --help`, `query_device.py --help`, and `git diff --check` passed.
- Static inspection found no function, class, main guard, coroutine, `asyncio`,
  OPC UA Value write, or Method call in the relay script.
- The current canonical skill package contains no strict-audit executable, so
  the repository instruction's historical strict-audit command was unavailable.

No live HiCube read, InfluxDB upload/query, Supervisor action, or remote Git
operation was performed for this refactor.

## 2026-08-28 historical CSV importer and direct CLI refactor

At the user's direction, both one-shot CLI files now use the repository's direct
sequential script shape. `query_device.py` and `upload_csv.py` have no function,
class, `main()` wrapper, main guard, or async code. Whole-script tests execute
the production files with `runpy` while replacing only their device, InfluxDB,
stdin, and process-argument boundaries.

The discovery CLI retains its explicit bounded CIDR, optional port, timeout,
concurrency, text/JSON output, and exit-status behavior. Network scanning and
all OPC UA behavior remain in `HiCubeNeoClient.discover_devices()`; the CLI does
not add a Value write, Method call, or telemetry read.

The new `upload_csv.py` accepts one or more PVViewer G1 pressure CSV files plus
`-SN`/`--serial-number`, prompting on stdin when the option is omitted. It
validates the complete selection before credentials, builds one records
dictionary array, and either summarizes it under `--dry-run` or submits it in
one synchronous call without an automatic retry. It preserves measurement
`pfeiffer_hicube_neo`, tag `Serial number`, float field
`G1 Pressure[Torr]`, and the `760 / 1013.25` hPa-to-Torr conversion. Imported
points are intentionally pressure-only and use aware CSV `SourceTimeStamp` in
UTC for their historical point time; `main.py` retains collector UTC for live
station-wide snapshots.

The supplied ignored local export was characterized before implementation. It
contains 71,706 rows from `2026-08-27T18:45:05.776Z` through
`2026-08-29T03:35:53.615Z`, with values from `2.4e-07` through `929` hPa. Two
rows carry nonzero OPC UA information bits but still have Good severity. Eleven
opaque `PrimaryKey` cells contain NUL padding; that unused export key is not
interpreted. All source timestamps are unique, so the file has no InfluxDB point
collision under its one supplied serial tag.

A current dry-run of the final direct script used the user-confirmed serial
without printing it:

```text
uv --cache-dir .uv-cache run --no-sync python upload_csv.py \
  ".agents/.agents.local/20260827 NEO 80 pumping station.csv" \
  -SN <REDACTED> --dry-run
```

It prepared all 71,706 records, reported the source time and pressure ranges,
accepted the two Good-with-information rows, exited successfully, did not open
the auth file, and did not contact or upload to InfluxDB.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **75 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- `upload_csv.py --help` and `query_device.py --help` exited successfully with
  the documented arguments; discovery with no network printed its full scoped
  help and requested the preserved non-success status.
- Static AST tests confirm that `main.py`, `query_device.py`, and
  `upload_csv.py` contain no production function or class definitions and no
  main guard.
- `git diff --check` passed. The current canonical skill package still contains
  no strict-audit executable, so that historical audit could not be run.

The current GitHub inventory exposed eleven public Sinclair relays. SensorPush
commit `d58fde86b33a` supplied the source-timestamp historical list-write
precedent, while current HiCube and SEAS supplied the direct synchronous script
shape. SensorPush's stale auth/import paths were not copied. The target's
`origin/main` is now configured and reachable, superseding the older README
claim that the parent repository was unpublished.

No live HiCube read, OPC UA network scan, InfluxDB upload/query, credential
inspection, Supervisor action, or service activation was performed for this
work.

## 2026-08-29 historical upload batching and progress

Before this change, the complete historical records dictionary array was sent
through one synchronous InfluxDB request. The existing importer and direct CLI
work was first committed as `1490fb5` so the requested upload-control change has
a clean baseline.

`upload_csv.py` now writes synchronous batches of 100 records by default and
accepts a positive `--batch-size N` override. It prints
`Uploading N pressure record(s)...` before writing, then updates one terminal
progress bar after each successful batch. Progress is expressed only as `i/N`;
no percentage is calculated or displayed. `--at-once` retains the former
complete-array single request and intentionally displays no progress bar. The
two upload-mode options are mutually exclusive.

No request is retried automatically. A failure or interruption reports the
number of records in earlier requests that returned successfully. When the
current request raised, its outcome is identified as potentially ambiguous.
This makes the partial-success boundary visible without claiming that the
failed request stored no records.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **81 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- Ruff format checks for `upload_csv.py` and `test_upload_csv.py`,
  `git diff --check`, and the direct-script static check passed.
- Whole-script tests cover default 100-record batches, a custom batch size,
  `i/N` output without `%`, `--at-once`, invalid/conflicting options, first-write
  failure, confirmed partial completion, no retry, and client cleanup.
- The current canonical skill package still contains no strict-audit
  executable, so that check was unavailable.

No live device access, real CSV upload, InfluxDB request/query, credential
inspection, Supervisor action, or service activation was performed.

## 2026-08-31 optional split local stream logs

At the user's direction, `main.py` now accepts `--local-log`. The option tees
the existing terminal output to separate ignored append-only files at
`logs/hicube-neo-to-influxdb_out.log` and
`logs/hicube-neo-to-influxdb_err.log`. It does not add a settings key or a
measurement-data logger, and the default no-option behavior is unchanged. The
supplied Supervisor configurations retain their existing separate rotating
stdout/stderr logs and do not enable the app-level option.

The current default branches of all eleven accessible Sinclair relays were
rechecked. Ten rely on process-manager stdout/stderr capture; Pico TC-08 is the
only app with its own configurable measurement/error data logs, which were not
copied because they serve a different acquisition workflow. The target keeps
its direct sequential `main.py`; the small reusable tee lifecycle is isolated
in `supervisor/supervisor_helper.py`.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **82 passed**.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- `main.py --help` exposes `--local-log`, and the whole-script test confirms
  terminal teeing, stream separation, append behavior across two runs, and
  cleanup.
- `git diff --check`: passed.
- The canonical skill package contains no strict-audit executable, so that
  requested check was unavailable.

No live HiCube read, OPC UA network scan, InfluxDB upload/query, credential
inspection, Supervisor action, or service activation was performed.

## 2026-09-01 settings-controlled upload and local logging correction

The previous `--local-log` CLI design was corrected at the user's direction.
`settings.toml` now independently requires `enable_local_logging` and
`enable_influxdb_upload`. The local setting uses the user's clearer
source-specific name instead of Pico TC-08's shorter `enable_logging`, without
copying Pico's measurement-log implementation. The direct relay reads both
trusted boolean values without a configuration layer. `--dry-run` overrides
both to false, so it does not load credentials, construct an InfluxDB client,
upload, create `logs/`, or append either local stream file.

With dry-run off, disabled upload still acquires and reports snapshots without
opening credentials. Enabled local logging tees terminal output to the separate
append-only stdout/stderr files added in the preceding change. The distributed
template defaults upload on and local logging off to preserve the relay's prior
default behavior; the ignored deployment settings file was migrated to the same
two explicit values without changing its source address or timing values.

Current offline checks:

- `uv --cache-dir .uv-cache run --no-sync pytest -q`: **83 passed**. The
  whole-script suite covers the setting combinations, dry-run precedence,
  credential isolation, separated tee output, append behavior, and cleanup.
- `uv --cache-dir .uv-cache run --no-sync ruff check . --exclude imaq-secret`:
  **all checks passed**.
- The ignored deployment `settings.toml` parsed with only the allowed keys and
  both new values as TOML booleans. `main.py --help` exposes only `--settings`,
  `--once`, and `--dry-run`; the rejected `--local-log` option is absent.
- `git diff --check`: passed.
- The canonical skill package contains no strict-audit executable, so that
  requested check was unavailable.
- No InfluxDB schema, timestamp, source protocol, retry, or deployment behavior
  changed.

No live HiCube read, OPC UA network scan, InfluxDB upload/query, credential
inspection, Supervisor action, or service activation was performed.


## 2026-09-16 standard signal shutdown

The user authorized replacing synchronous signal-handler `threading.Event`
coordination with `signal.default_int_handler` for SIGINT and SIGTERM.
Both now interrupt reads, uploads, and `time.sleep` through `KeyboardInterrupt`,
run existing `finally` cleanup, and exit 130 without polling retries. Source
protocols, schema, normal scheduling, and ordinary failure policies are unchanged.

- `uv run --no-sync python -m pytest -q`: 89 passed.
- Six new cases invoke the registered handler during acquisition, upload, and
  sleep for each signal; they verify cleanup and absence of source retry.
- Ruff and Git whitespace checks passed.
- Tests use synthetic source and InfluxDB boundaries. No live device connection,
  upload, startup wrapper, service restart, or deployed configuration change was
  performed for this task. Windows service signal delivery is not qualified by
  these in-process handler tests.
