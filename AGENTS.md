# hicube-neo-to-influxdb Agent Instructions

## Goal

Maintain a synchronous snapshot relay from Pfeiffer HiCube Neo to InfluxDB without
changing its documented Grafana schema accidentally.

## Safety and compatibility

The simplified source implementation and schema are present as of 2026-08-28.
Before changing protocol or schema behavior, read `.agents/HANDOFF.md`,
`.agents/PROTOCOL.md`, and `.agents/VALIDATION.md`. The archived handoff still
contains its original plan-review gate; do not infer authorization for an
InfluxDB write or service activation from implementation work alone.

The live OPC UA server exposes writable, control-capable nodes. Every OPC UA
path in the relay, discovery CLI, and validation workflow is read-only: never
write Values or call Methods. `upload_csv.py` can write only prepared historical
records to InfluxDB after the required dry-run and authorization. Treat a change
to measurement, tags, fields, field types, or timestamp policy as a
Grafana-visible migration requiring explicit review.

Do not upload to InfluxDB or enable Supervisor until the user separately and
explicitly authorizes that external action after reviewing a current dry-run.

## File ownership

- `hicube_neo_client.py` is the source of truth for connection, exact PVViewer
  NodeIds, read quality, protocol parsing, and normalized snapshots.
- `main.py` is the source of truth for settings, acquisition policy, InfluxDB
  record names, failure accounting, CLI behavior, signals, and cleanup. It is a
  sequential top-level script; do not introduce `main()`, orchestration helper
  methods, configuration loaders, record builders, or service/runner classes
  without an explicit user request.
- `query_device.py` is a thin read-only discovery CLI over
  `HiCubeNeoClient.discover_devices()`; keep scan and protocol behavior in the
  client module. It is a direct sequential top-level script without functions,
  classes, or a `main()` wrapper.
- `upload_csv.py` is the one-shot historical G1 pressure importer. It is a
  direct sequential top-level script and must mirror `main.py`'s existing
  measurement, `Serial number` tag, `G1 Pressure[Torr]` field, float type, and
  conversion. It uses the CSV `SourceTimeStamp` only to preserve historical
  observation time and must not add importer settings to `settings.toml`.
  Authorized uploads use synchronous batches of 100 records by default with
  successful-batch `i/N` progress; `--batch-size` changes that bound and
  `--at-once` preserves a one-request path without a progress bar. Never retry
  an importer write automatically, and report confirmed partial completion.
- Startup wrappers execute the prepared `.venv` interpreter and must not run
  dependency resolution during a restart.

## Working rules

- Use `uv` for Python dependency and test commands.
- Keep deployer values in ignored `settings.toml` and credentials in the private
  `imaq-secret` submodule. Never print or commit credential values.
- Keep live source-facing attributes in `snake_case` and map them to documented,
  human-readable InfluxDB names only in `main.py`. The historical importer may
  repeat only the exact existing pressure mapping required to construct its
  sparse compatible points; `main.py` remains the schema authority.
- Keep `settings.toml` limited to `host`, optional `port`, `interval_s`,
  `timeout_s`, `enable_local_logging`, and `enable_influxdb_upload`. `host`
  accepts a hostname or IP literal without a scheme or embedded port; omitted
  ports use 4840. The measurement, recovery policy, and credential path are
  deliberate application constants.
- Read the trusted local settings directly. Do not add redundant input parsing,
  validation frameworks, or settings classes to `main.py`.
- Preserve measurement, tag, field, timestamp, and CLI compatibility unless a
  migration is explicitly requested.
- One unresolved source failure receives one reconnect and retry. Lifetime
  failures do not reset after success and raise at the configured threshold.
- Multi-device mode is false. One batch read becomes one station-wide point.
- `enable_local_logging` and `enable_influxdb_upload` independently control the
  separate ignored stdout/stderr files under `logs/` and upload. `--dry-run`
  bypasses both even when their settings are true. Local logging preserves
  terminal output and is not a separate measurement-data logger; Supervisor
  still owns and rotates service logs. Protocol notes are enabled.
- Do not add unverified P1/P2 semantic roles, P1C1 configuration values, or the
  uncharacterized `P1_STATUS`/`P2_STATUS` nodes to the schema.
- Keep `README.md` as a self-contained operator manual. Reconcile every CLI,
  setting, schema, timestamp, recovery, startup, Supervisor, credential-path,
  and validation claim with the finished repository. Put implementation and
  contributor-only material, when useful, under one final exact
  `## Developer's note` heading.

## Verification

Run the skill's strict audit when its executable is available, plus offline
tests and Ruff, before live access. Run `main.py --once --dry-run` before one
authorized live snapshot upload, and run `upload_csv.py --dry-run` over the
complete selected files before an authorized historical batch upload. State
when the audit, hardware, network, account, or InfluxDB checks were not available
instead of treating historical results as current evidence.
