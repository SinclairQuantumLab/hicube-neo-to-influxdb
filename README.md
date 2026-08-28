# hicube-neo-to-influxdb

Read one Pfeiffer HiCube Neo pumping station through its PVViewer OPC UA server
and relay each station-wide snapshot to InfluxDB for Grafana. Device access is
read-only: the app reads Values but never writes a Value or calls a Method.

## Requirements

- A powered HiCube Neo with its PVViewer OPC UA server enabled and reachable
- Git, Python 3.11 or newer, and [`uv`](https://docs.astral.sh/uv/)
- Access to the private `imaq-secret` repository for InfluxDB uploads

## Installation

1. Clone the repository and its credential submodule into the standard project
   directory:

    ```bash
    cd "$HOME/Projects"
    git clone --recurse-submodules https://github.com/SinclairQuantumLab/hicube-neo-to-influxdb.git
    cd hicube-neo-to-influxdb
    ```

    > **NOTE**: the `--recurse-submodules` option clones [`imaq-secret`](https://github.com/SinclairQuantumLab/imaq-secret.git) repo for the credential to access to our InfluxDB together at the right location in this repo.

2. Install the project dependencies:

    ```bash
    uv sync
    ```

3. Create the local settings file.

    ```
    cp settings.toml.template settings.toml
    ```

    Edit `settings.toml` and enter the HiCube Neo hostname or IP address as
    `host`. Do not include `opc.tcp://`. Add the separate optional `port`
    setting only when the device does not use port 4840. The template comments
    describe the supported settings.

4. Optional: if the IP address is unknown, scan an authorized local network and
   use the address reported for the verified candidate:

    ```bash
    uv run python query_device.py 192.0.2.0/24
    ```

5. Optional: if Supervisor is already installed, copy the ready-to-use
   configuration for the host into its `conf.d` directory.

    Windows PowerShell:

    ```powershell
    Copy-Item .\supervisor\hicube-neo-to-influxdb.windows.conf "$HOME\Projects\supervisor\conf.d\hicube-neo-to-influxdb.conf"
    ```

    Linux:

    ```bash
    cp supervisor/hicube-neo-to-influxdb.linux.conf "$HOME/Projects/supervisor/conf.d/hicube-neo-to-influxdb.conf"
    ```

    Both configurations expect this repository at
    `$HOME/Projects/hicube-neo-to-influxdb`, use the prepared `.venv`, and ship
    with `autostart=false`. Their startup wrappers are `Startup.ps1` and
    `Startup.sh`.

## Usage

1. Read and print one real snapshot without loading InfluxDB credentials or
   uploading data:

    ```bash
    uv run python main.py --settings settings.toml --once --dry-run
    ```

2. After reviewing the dry-run record, upload one snapshot:

    ```bash
    uv run python main.py --settings settings.toml --once
    ```

    Uploads read `imaq-secret/auth.toml`. Query the new point back and verify its
    schema and timestamp before continuous operation.

3. Run continuously:

    ```bash
    uv run python main.py --settings settings.toml
    ```

The first polling cycle starts immediately. `interval_s` controls the time
between cycle starts, while `timeout_s` limits one OPC UA connection or request.
If a source operation fails, the relay closes the session, reconnects
immediately, and retries once. The third unresolved lifetime failure exits the
process so Supervisor can restart it. Successful cycles do not reset that
counter.

Stop a foreground process with `Ctrl+C`. The relay closes its OPC UA and
InfluxDB clients during normal shutdown and signal handling. Supervisor owns the
continuous-process stdout and stderr logs.

## Data written to InfluxDB

Each successful batch read becomes one point with this fixed schema:

| Kind | Exact InfluxDB name | Type or value |
| --- | --- | --- |
| Measurement | `pfeiffer_hicube_neo` | fixed |
| Tag | `Serial number` | P1/TC 80 electronic-drive serial |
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
| Field | `G1 Pressure[Torr]` | float |

PVViewer supplies `G1_pressure` in mbar; the relay converts it to Torr when it
builds the InfluxDB record. The point timestamp is the collector's aware UTC
time immediately after the single batch read.

The P1 serial, both actual-speed fields, and pressure are required. Other fields
are omitted only when their optional node is unavailable or contains a Good null
value. A bad-status or malformed required value rejects the snapshot.

`Serial number` comes from `P1_355_Serial No`: it identifies the P1/TC 80
electronic drive, not a separately verified station-level or turbo-pump-body
serial number.

## Troubleshooting

- If discovery finds no verified candidate, confirm the device and PVViewer OPC
  UA server are on, the network reaches the device, and the selected port is
  allowed.
- If settings validation fails, keep `settings.toml` limited to `host`, optional
  `port`, `interval_s`, and `timeout_s`, following `settings.toml.template`.
- If reads time out, increase `timeout_s`; changing `interval_s` does not change
  request timeouts.
- If uploads fail, verify the private InfluxDB configuration and return to
  `--once --dry-run` to isolate device access from InfluxDB.
- If Supervisor cannot start the app, run `Startup.ps1` or `Startup.sh` manually
  and inspect Supervisor's stderr log.

## Validation status

Read-only discovery and dry-run checks succeeded against the known HiCube Neo
on 2026-08-28. One historical point was uploaded and queried back under the old
`HiCubeNeo` measurement with `source` and `Serial number` tags and pressure in
mbar.

The current `pfeiffer_hicube_neo` schema uses only the `Serial number` tag and
stores pressure in Torr. It has passed offline tests but has not yet received a
current live dry-run or InfluxDB upload. Supervisor activation, signed or
encrypted OPC UA, and a broader subnet scan have not been validated.

## Developer's note

- The verified device accepts an anonymous OPC UA connection without message
  security. Signed or encrypted endpoints are not currently supported.
- The documented GitHub clone URL is the intended publication location. The
  current local repository has no remote, and that GitHub repository must be
  created before a fresh clone can succeed.
