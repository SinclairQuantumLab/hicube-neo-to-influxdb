# hicube-neo-to-influxdb

Read one Pfeiffer HiCube Neo pumping station through its PVViewer OPC UA server
and relay each station-wide snapshot to InfluxDB for Grafana. Device access is
read-only: the app reads Values but never writes a Value or calls a Method.

## Requirements

- A powered HiCube Neo with its PVViewer OPC UA server enabled and reachable
- Git, Python 3.11 or newer, and [`uv`](https://docs.astral.sh/uv/)
- Access to the private `imaq-secret` repository when InfluxDB upload is enabled

## Installation

1. Clone the repository and its credential submodule into the standard project
   directory:

    ```bash
    cd "$HOME/Projects"
    git clone --recurse-submodules https://github.com/SinclairQuantumLab/hicube-neo-to-influxdb.git
    cd hicube-neo-to-influxdb
    ```

    > **NOTE**: the `--recurse-submodules` option clones [`imaq-secret`](https://github.com/SinclairQuantumLab/imaq-secret.git) repo for the credential to access to our InfluxDB together at the right location in this repo.

    For an existing checkout that is missing the credential submodule, run:

    ```bash
    git submodule update --init --recursive
    ```

2. Install the project dependencies:

    ```bash
    uv sync
    ```

3. Create and edit a `settings.toml` file from `settings.toml.template` template.

    ```bash
    cp settings.toml.template settings.toml
    ```

    Keep this file limited to `host`, optional `port`, `interval_s`,
    `timeout_s`, `enable_local_logging`, and `enable_influxdb_upload`. The two
    boolean settings independently control local stdout/stderr log files and
    InfluxDB upload. `host` is a hostname or IP literal without `opc.tcp://` or
    an embedded port; omitted `port` uses 4840. `interval_s` sets the time
    between polling-cycle starts, while `timeout_s` bounds one connection or
    request.

    If the address is unknown, scan only an explicit CIDR with
    `query_device.py`:

    ```bash
    uv run python query_device.py 192.0.2.0/24
    ```

    Discovery never infers a network and accepts at most 4,096 addresses.
    `--port`, `--timeout-s`, and `--concurrency` control the bounded scan;
    `--json` selects machine-readable output. Run `query_device.py --help` for
    all examples. It exits 1 when no HiCube Neo candidate is verified.

4. Optional: to register with Supervisor, copy the appropriate ready-to-use
   `supervisor/hicube-neo-to-influxdb.linux.conf` or
   `supervisor/hicube-neo-to-influxdb.windows.conf` file into the platform's
   Supervisor `conf.d` directory.


## Usage

1. Read and print one real snapshot without loading InfluxDB credentials,
   uploading data, or writing local log files:

    ```bash
    uv run python main.py --settings settings.toml --once --dry-run
    ```

2. Set `enable_influxdb_upload = true`. After reviewing the dry-run record and
   receiving separate explicit authorization, upload one snapshot:

    ```bash
    uv run python main.py --settings settings.toml --once
    ```

    Uploads read `imaq-secret/auth.toml`. Query the new point back and verify its
    schema and timestamp before continuous operation.

3. Run continuously:

    ```bash
    uv run python main.py --settings settings.toml
    ```

With `enable_local_logging = true`, the app retains terminal output while
appending stdout to `logs/hicube-neo-to-influxdb_out.log` and stderr to
`logs/hicube-neo-to-influxdb_err.log`. `--dry-run` overrides both boolean
settings: it neither uploads nor writes local log files. With
`enable_influxdb_upload = false` outside dry-run, the relay still reads and
reports snapshots but does not load credentials or contact InfluxDB.

The first polling cycle starts immediately. `interval_s` controls the time
between cycle starts, while `timeout_s` limits one OPC UA connection or request.
If a source operation fails, the relay closes the session, reconnects
immediately, and retries once. The third unresolved lifetime failure exits the
process so Supervisor can restart it. Successful cycles do not reset that
counter.

`Ctrl+C` (SIGINT) and SIGTERM use Python's `signal.default_int_handler`:
they interrupt the current read, upload, or sleep through `KeyboardInterrupt`
and run the existing `finally` cleanup (exit code 130). Shutdown does not wait
for a complete polling cycle. An interrupted upload may already have reached
InfluxDB; it is not retried during shutdown.

Stop a foreground process with `Ctrl+C`. The relay closes its OPC UA and
InfluxDB clients during normal shutdown and signal handling. The supplied
Supervisor configurations already capture and rotate stdout and stderr
separately. Set `enable_local_logging = false` when those service logs are
sufficient. After each successful upload, stdout shows G1 pressure plus the
P1/P2 speeds and error codes.

## Data written to InfluxDB

PVViewer uses `P1` for the HiPace turbo-pump channel and its integrated TC 80
drive, `P2` for the separate MVP 030 pump, and `G1` for the PKR 2x1 (CC)
pressure-gauge channel.

Each successful live batch read becomes one point with this fixed schema:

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
- If settings loading fails, keep `settings.toml` to the values shown in
  `settings.toml.template`.
- If reads time out, increase `timeout_s`; changing `interval_s` does not change
  request timeouts.
- If uploads fail, verify the private InfluxDB configuration and return to
  `--once --dry-run` to isolate device access from InfluxDB.
- If Supervisor cannot start the app, run `Startup.ps1` or `Startup.sh` manually
  and inspect Supervisor's stderr log.


## Tool: Batch uploading [UaExpert](https://www.unified-automation.com/products/development-tools/uaexpert.html)'s local `csv` files

`upload_csv.py` upload batchs of records in `.csv` files saved by exports [UaExpert](https://www.unified-automation.com/products/development-tools/uaexpert.html) GUI software for OPC UA, whose exact header is
`PrimaryKey,DataType,Value,StatusCode,SourceTimeStamp,ServerTimeStamp` where `value` here refers to the pressure in hPa.
The `.csv` files do not contain device identity, so provide the same P1/TC 80 serial used by the live relay with `-SN` or `--serial-number`.
If the option is omitted, the script asks for the serial on stdin.

### Usage

Run the commandline below with appropriate options and arguments:

```powershell
uv run upload_csv.py [-h] [-SN SERIAL_NUMBER] [--dry-run] [--batch-size N | --at-once] csv_files [csv_files ...]
```

| Argument | Description | Default |
| --- | --- | --- |
| `-h`, `--help` | Show command help and exit | off |
| `csv_files` | One or more UaExpert pressure CSV paths | required |
| `-SN`, `--serial-number` | P1/TC 80 serial tag | prompt on stdin |
| `--dry-run` | Validate and summarize without credentials or upload | off |
| `--batch-size N` | Records per synchronous InfluxDB request | `100` |
| `--at-once` | Upload all records in one request; cannot be combined with `--batch-size` | off |

1. First validate the complete batch without loading credentials or contacting InfluxDB:

    ```bash
    uv run python upload_csv.py "path/to/first.csv" "path/to/second.csv" \
      -SN "<P1_SERIAL_NUMBER>" --dry-run
    ```

2. After reviewing that current dry-run and receiving separate authorization for the batch write, run the same command without `--dry-run`:

    ```bash
    uv run python upload_csv.py "path/to/first.csv" "path/to/second.csv" \
      -SN "<P1_SERIAL_NUMBER>"
    ```

The script validates every row and prepares the complete records dictionary array before loading credentials.


## Developer's note

- The verified device accepts an anonymous OPC UA connection without message
  security. Signed or encrypted endpoints are not currently supported.
