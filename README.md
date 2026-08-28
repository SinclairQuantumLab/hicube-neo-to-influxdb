# hicube-neo-to-influxdb

Read the current state of one Pfeiffer HiCube Neo through its PVViewer OPC UA
server and send each station-wide snapshot to InfluxDB for Grafana. One process
monitors one HiCube Neo and writes one point per polling cycle.

The connection to the pumping station is read-only. This app reads OPC UA Value
attributes but never writes a Value or calls a Method. It supports the verified
HiCube Neo `P1_*`, `P2_*`, and `G1_pressure` nodes described in this manual; it
is not a generic client for other Pfeiffer or PVViewer products.

## Requirements

- A powered HiCube Neo with its PVViewer OPC UA server enabled
- A computer that can reach the HiCube Neo on its OPC UA TCP port (4840 by
  default)
- Python 3.11 or newer, Git, and [`uv`](https://docs.astral.sh/uv/)
- This repository checkout
- Access to the private `imaq-secret` repository for InfluxDB uploads; it is not
  needed for discovery or dry-run

The current checkout has no parent Git remote, so there is not yet a verified
clone URL to publish here. Place the checkout at the standard lab location,
`$HOME/Projects/hicube-neo-to-influxdb`, or adjust the Supervisor templates if
another location is used.

The verified device accepts an anonymous OPC UA connection without message
security at `opc.tcp://IP_ADDRESS:4840`. A different TCP port can be selected in
`settings.toml`. Signed or encrypted endpoints are not currently supported by
this app.

## Quick start

From the repository root, create the locked Python environment and a local
settings file.

Windows PowerShell:

```powershell
uv sync --locked
Copy-Item .\settings.toml.template .\settings.toml
```

Linux:

```bash
uv sync --locked
cp settings.toml.template settings.toml
```

Edit `settings.toml` and replace the documentation-only address with the
HiCube Neo's IP address. Do not include `opc.tcp://`. Append `:PORT` only when
the device does not use the default port 4840.

```toml
ip_address = "192.0.2.1"
interval_s = 1
timeout_s = 1
```

Read one real snapshot without loading credentials or uploading anything:

```bash
uv run python main.py --settings settings.toml --once --dry-run
```

A successful first run prints a line beginning with:

```text
Iteration 1: dry-run record, not uploaded:
```

The line is followed by the complete InfluxDB record that would be written, and
the process exits. Review its measurement, tags, fields, and timestamp before
proceeding to an upload-enabled run.

## Find the HiCube Neo on the network

If the IP address is unknown, scan an explicit network that this computer is
authorized to probe. Replace the documentation-only CIDR below with the host's
actual local network:

```bash
uv run python query_device.py 192.0.2.0/24
```

The command checks TCP port 4840 by default and then verifies each open
candidate by connecting read-only, resolving the PVViewer namespace, and
reading only `P1_355_Serial No`. It does not browse the full address space or
read telemetry. Add `--port PORT` to search a nondefault OPC UA port.

A verified device looks like this:

```text
Found 1 host(s) with TCP/4840 open in 192.0.2.0/24; verified 1 HiCube Neo candidate(s).

[1] 192.0.2.1
  Endpoint: opc.tcp://192.0.2.1:4840
  Verified HiCube Neo: yes
  P1 serial number: <redacted>
```

Use the verified address as `ip_address` in `settings.toml`, appending the
reported nondefault port when applicable. An unverified candidate has the
selected port open but does not expose the expected namespace and P1 serial
node; its warning explains the failed check. The command exits with status 1
when no HiCube Neo is verified.

Useful options:

```bash
uv run python query_device.py 192.0.2.0/24 --timeout-s 3 --concurrency 32
uv run python query_device.py 192.0.2.0/24 --port 3020
uv run python query_device.py 192.0.2.0/24 --json
```

The largest accepted network contains 4096 addresses. Keep the network narrow;
the relay needs only one verified address.

## Configure the relay

`settings.toml` is local and ignored by Git. This app uses three top-level
values:

| Setting | Valid value | Template value | Purpose |
| --- | --- | ---: | --- |
| `ip_address` | IP address, optionally followed by `:PORT` | `<IP_ADDRESS>[:<PORT#>]` placeholder | Address and optional port used to build the OPC UA endpoint |
| `interval_s` | Finite number greater than 0, seconds | `1` | Time between continuous polling-cycle starts |
| `timeout_s` | Finite number greater than 0, seconds | `1` | OPC UA connection and request timeout |

Increase `timeout_s` if a reachable device responds too slowly for the template
value. The interval and timeout have different roles: `interval_s` controls how
often a new snapshot cycle starts, while `timeout_s` bounds one connection or
request.

When no port is present, the relay uses 4840. Use `192.168.1.35:3020` for a
nondefault IPv4 port. A bare IPv6 address uses 4840; use
`[2001:db8::1]:3020` to select a port for IPv6.

The measurement, source tag, failure threshold, recovery policy, and credential
path are fixed for this HiCube Neo app. There is no `[source]` table and no
`measurement`, `device_identifier`, or `reconnect_delay_s` setting. The device
identifier is read from the P1/TC 80 electronic-drive serial node.

### InfluxDB credentials

Before the first authorized upload, initialize the private submodule:

```bash
git submodule update --init --recursive
```

Uploads read `imaq-secret/auth.toml`. It must contain an `[influxdb]` table with
nonempty `url`, `token`, `org`, and `bucket` values. Never copy those values
into `settings.toml`, this README, or logs. Dry-run does not open the auth file
or create an InfluxDB client.

## Run the relay

Commission the relay in this order.

### 1. Read one sample without uploading

```bash
uv run python main.py --settings settings.toml --once --dry-run
```

This exercises the real OPC UA connection, batch read, value validation, and
InfluxDB record conversion, then prints the record and exits.

### 2. Upload one sample

Run this only after reviewing a current dry-run and receiving authorization to
write to the configured InfluxDB bucket:

```bash
uv run python main.py --settings settings.toml --once
```

Success prints `Iteration 1: uploaded one snapshot`. Query that point back and
verify the schema and UTC timestamp before continuous operation.

### 3. Run continuously

```bash
uv run python main.py --settings settings.toml
```

The first cycle starts immediately. Later cycles start at monotonic
`interval_s` deadlines. Cycles never overlap, missed cycles are not replayed,
and an overrun moves the next deadline to one interval after the current cycle.

The same healthy OPC UA session is reused. When a connection or read fails, the
relay closes that session, reconnects immediately, and retries the read once.
There is no separate reconnect delay. If the retry or InfluxDB write still
fails, the cycle consumes one lifetime failure. Successful cycles do not reset
the counter; the third unresolved failure exits nonzero so Supervisor can
restart the process.

Stop a foreground run with `Ctrl+C`. SIGINT and SIGTERM stop new work and close
the OPC UA session and InfluxDB client. Normal status goes to stdout; warnings
and errors go to stderr.

## Data written to InfluxDB

Every successful batch read becomes one point with this fixed schema:

| Kind | Exact InfluxDB name | Type or value |
| --- | --- | --- |
| Measurement | `HiCubeNeo` | fixed |
| Tag | `source` | `HiCube Neo` |
| Tag | `Serial number` | P1/TC 80 electronic-drive serial from `P1_355_Serial No` |
| Field | `P1 Error Code` | string |
| Field | `P1 Actual Speed[Hz]` | float |
| Field | `P1 Drive Current[A]` | float |
| Field | `P1 Pump Operating Hours[h]` | float |
| Field | `P1 Drive Voltage[V]` | float |
| Field | `P1 Drive Power[W]` | float |
| Field | `P1 Pump Cycles` | integer |
| Field | `P1 Pump Bottom Temperature[degC]` | float |
| Field | `P2 Error Code` | string |
| Field | `P2 Actual Speed[Hz]` | float |
| Field | `P2 Drive Current[A]` | float |
| Field | `P2 Pump Operating Hours[h]` | float |
| Field | `P2 Drive Voltage[V]` | float |
| Field | `P2 Drive Power[W]` | float |
| Field | `P2 Pump Temperature[degC]` | float |
| Field | `G1 Pressure[mbar]` | float |

The point time is the collector's aware UTC time taken immediately after the
single OPC UA batch read. Individual PVViewer Values can have different source
timestamps, so no one Value's timestamp is presented as the time of the whole
station snapshot.

The P1 serial, both actual-speed fields, and pressure are required. A missing,
null, malformed, or bad-status required value rejects the snapshot. Other
telemetry is omitted only when the server reports `BadNodeIdUnknown` or a Good
null value. Other bad status codes reject the snapshot instead of silently
writing partial data.

`P1` is the HiPace turbo-pump channel exposed through its integrated TC 80
electronic drive; `P2` is the separate MVP030 pump channel. `Serial number` is
the TC 80 serial reported by P1, not a separately verified station-level HiCube
serial or the serial printed on the turbo-pump body. The existing tag name is
retained for Grafana compatibility.

## Run automatically with Supervisor

Prepare the relay first with `uv sync --locked`, `settings.toml`, the private
submodule, a successful current dry-run, and one authorized upload that has been
queried back. The startup wrappers run the prepared project `.venv` directly
and never resolve dependencies during a restart.

Both app templates use the program name `hicube-neo-to-influxdb`, five bounded
startup retries, `autorestart=unexpected`, and rotated stdout/stderr logs. They
ship with `autostart=false`; keep that setting until the managed test run below
succeeds.

### Windows

The supported host manager is the current Sinclair
[`supervisor-windows`](https://github.com/SinclairQuantumLab/supervisor-windows)
project, installed as `$HOME\Projects\supervisor` and run for the logged-in user
through Task Scheduler. If it is not installed, prepare it first:

```powershell
Set-Location "$HOME\Projects"
git clone https://github.com/SinclairQuantumLab/supervisor-windows.git supervisor
Set-Location .\supervisor
uv sync
Copy-Item .\supervisord.conf.template .\supervisord.conf
```

Replace `<PASSWORD>` in `supervisord.conf`, then register and start its scheduled
task:

```powershell
powershell -ExecutionPolicy Bypass -File .\mount-supervisord-task-scheduler.ps1 -RunNow
```

From the HiCube relay directory, install this app's configuration and load it:

```powershell
Copy-Item .\supervisor\windows.conf.template "$HOME\Projects\supervisor\conf.d\hicube-neo-to-influxdb.conf"
$supervisorCtl = "$HOME\Projects\supervisor\.venv\Scripts\supervisorctl.exe"
& $supervisorCtl -u "<USERNAME>" -p "<PASSWORD>" update
& $supervisorCtl -u "<USERNAME>" -p "<PASSWORD>" start hicube-neo-to-influxdb
& $supervisorCtl -u "<USERNAME>" -p "<PASSWORD>" status
```

`supervisor/windows.conf.template` launches `Startup.ps1` from
`$HOME\Projects\hicube-neo-to-influxdb`. Its logs are written under
`$HOME\Projects\supervisor\logs`.

### Linux

The supported host manager is the current Sinclair
[`supervisor-linux`](https://github.com/SinclairQuantumLab/supervisor-linux)
project, installed as `$HOME/Projects/supervisor` and run by systemd as the
deployment user. If it is not installed, prepare it first:

```bash
cd "$HOME/Projects"
git clone https://github.com/SinclairQuantumLab/supervisor-linux.git supervisor
cd supervisor
uv sync
cp supervisord.conf.template supervisord.conf
chmod 600 supervisord.conf
chmod +x supervisorctl.sh
```

Replace `<PASSWORD>` in `supervisord.conf`, then register and start the service:

```bash
sudo bash ./mount-supervisord-systemd.sh --run-now
```

From the HiCube relay directory, install this app's configuration and load it:

```bash
cp supervisor/linux.conf.template "$HOME/Projects/supervisor/conf.d/hicube-neo-to-influxdb.conf"
"$HOME/Projects/supervisor/supervisorctl.sh" update
"$HOME/Projects/supervisor/supervisorctl.sh" start hicube-neo-to-influxdb
"$HOME/Projects/supervisor/supervisorctl.sh" status hicube-neo-to-influxdb
```

`supervisor/linux.conf.template` launches `Startup_bash` from
`$HOME/Projects/hicube-neo-to-influxdb`. Its logs are written under
`$HOME/Projects/supervisor/logs`.

After the explicit managed run succeeds, stop it, change the installed app
configuration to `autostart=true`, run `supervisorctl update`, and verify one
unexpected-exit restart. Installing or enabling Supervisor is an operational
change and should be done only on the intended host.

## Troubleshooting

- **Configuration error:** `settings.toml` must define the three settings
  documented above. The address must not include a scheme; an optional port must
  be an integer from 1 through 65535. Both numeric settings must be finite and
  greater than zero.
- **No discovery candidate:** confirm the pumping station and PVViewer OPC UA
  server are on, the host is on a routed network that reaches the device, and
  the selected TCP port is allowed. Retry a small authorized network with the
  matching `--port` and a larger `--timeout-s`.
- **Port open but candidate unverified:** the endpoint may be a different OPC UA
  product, use a different PVViewer namespace, or lack the expected P1 serial
  node. Do not upload until a candidate verifies.
- **OPC UA security error:** this app currently uses Anonymous with
  SecurityPolicy None. A device configured to require signing, encryption, or a
  user identity needs a separately validated client change.
- **Read timeout or disconnect:** the relay already reconnects immediately and
  retries once. Increase `timeout_s` if the link is slow; `interval_s` does not
  change the request timeout.
- **A field is absent:** only optional unknown or Good-null nodes are omitted. A
  required or bad-status value rejects the complete snapshot and is logged as a
  failure.
- **InfluxDB upload fails:** verify reachability and the private `url`, `org`,
  `bucket`, and token permissions without printing the token. Return to
  `--once --dry-run` to isolate HiCube reads from InfluxDB.
- **Supervisor will not keep the app running:** run `Startup.ps1` or
  `Startup_bash` manually, then inspect the configured stderr log. A missing
  `.venv`, `settings.toml`, or private submodule must be fixed before Supervisor
  starts the relay.

## Validation status

On 2026-08-28, a read-only `/32` discovery verified the configured HiCube Neo,
and `--once --dry-run` returned all documented fields using `interval_s = 30`
and `timeout_s = 10`. The P1 serial was redacted from the validation record. No
OPC UA Value write or Method call was made.

After a fresh dry-run and explicit authorization on the same date, one snapshot
was uploaded and queried back. The returned point used measurement `HiCubeNeo`,
both documented tags, exactly 16 fields with their documented types, and the
collector's UTC timestamp. The serial tag was verified as nonempty but its value
was not recorded. Supervisor was not started as part of this check.

The following have not been validated for this project: signed or encrypted OPC
UA, Supervisor installation or restart behavior, and a broader subnet scan.
Treat those as pending operational checks, not as capabilities proven by the
current live evidence.
