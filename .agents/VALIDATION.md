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
- Static placeholder/safety search found no obsolete adapter, placeholder
  field, runtime OPC UA Value write, or Method-call path. The remaining
  `NotImplementedError` text is the intentional Windows signal-handler fallback
  catch in `main.py`.

Current live read-only check:

```text
uv run --no-sync python main.py --settings settings.toml --once --dry-run
```

- Connected successfully to the known HiCube Neo through Anonymous and
  SecurityPolicy None.
- Resolved the PVViewer namespace URI and read all 16 mapped Values in one Read
  service.
- Produced one `HiCubeNeo` record with `source` and `Device ID` tags, all
  documented fields, and a collector UTC timestamp.
- Dry-run did not load the absent auth file, construct an InfluxDB client, or
  upload data.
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
- No OPC UA Value write or Method call was issued.

Still not validated as of 2026-08-28:

- This workspace has no `.git` or `.gitmodules`, and the private `imaq-secret`
  checkout and auth file are absent. A prompt-free `git ls-remote` confirmed
  that the host's existing Git credentials can read the expected private
  `SinclairQuantumLab/imaq-secret` repository, but it was not cloned or
  inspected. The expected `SinclairQuantumLab/hicube-neo-to-influxdb`
  repository does not exist, so the user must choose or create the parent
  remote before `imaq-secret` can be installed as a submodule. No test upload or
  query-back verification was possible.
- No signed/encrypted OPC UA session was established.
- `supervisord` is not installed or on PATH. A zero-length
  `supervisorctl.exe` launcher exists under the user-local bin directory, but
  `uv tool list` reports no installed tools, so it is not treated as a working
  Supervisor installation. Supervisor was not enabled against the live project.
  Both supplied templates intentionally keep `autostart=false` until upload
  validation and separate activation approval.
