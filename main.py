"""Poll one Pfeiffer HiCube Neo and relay read-only snapshots to InfluxDB."""

from __future__ import annotations

import argparse
import signal
import threading
import time
import tomllib
from pathlib import Path

import influxdb_client
from influxdb_client.client.write_api import SYNCHRONOUS

from hicube_neo_client import OPC_UA_PORT, HiCubeNeoClient
from supervisor.supervisor_helper import (
    LocalLogCapture,
    log,
    log_error,
    log_warn,
)

# >>>>> app configuration >>>>>

MEASUREMENT = "pfeiffer_hicube_neo"
EX_THRESHOLD = 3
MBAR_TO_TORR = 760.0 / 1013.25

# >>> load & parse config files >>>
PARSER = argparse.ArgumentParser(description="Relay Pfeiffer HiCube Neo to InfluxDB")
PARSER.add_argument("--settings", type=Path, default=Path("settings.toml"))
PARSER.add_argument("--once", action="store_true")
PARSER.add_argument("--dry-run", action="store_true")
ARGS = PARSER.parse_args()

SETTINGS_PATH = ARGS.settings.expanduser().resolve()
with SETTINGS_PATH.open("rb") as f:
    SETTINGS = tomllib.load(f)

INTERVAL_s = SETTINGS["interval_s"]
HOST = SETTINGS["host"]
PORT = SETTINGS.get("port", OPC_UA_PORT)
TIMEOUT_s = SETTINGS["timeout_s"]
INFLUXDB_UPLOAD_ENABLED = SETTINGS["enable_influxdb_upload"] and not ARGS.dry_run
LOCAL_LOGGING_ENABLED = SETTINGS["enable_local_logging"] and not ARGS.dry_run
# <<< load & parse config files <<<

# <<<<< app configuration <<<<<


# >>> load IMAQ secret >>>
AUTH = None
if INFLUXDB_UPLOAD_ENABLED:
    with open("imaq-secret/auth.toml", "rb") as f:
        AUTH = tomllib.load(f)
# <<< load IMAQ secret <<<


STOP_EVENT = threading.Event()
for SIGNAL_NUMBER in (signal.SIGINT, signal.SIGTERM):
    try:
        signal.signal(SIGNAL_NUMBER, lambda _signum, _frame: STOP_EVENT.set())
    except (OSError, RuntimeError, ValueError):
        pass


# >>> InfluxDB configuration >>>
INFLUXDB_CLIENT = None
INFLUXDB_WRITE_API = None
INFLUXDB_ORG = None
INFLUXDB_BUCKET = None
# <<< InfluxDB configuration <<<


# >>> HiCube Neo connection >>>
HICUBE_NEO_CLIENT = HiCubeNeoClient(
    host=HOST,
    port=PORT,
    timeout_s=TIMEOUT_s,
)
# <<< HiCube Neo connection <<<


LOCAL_LOG_CAPTURE = None
if LOCAL_LOGGING_ENABLED:
    LOCAL_LOG_CAPTURE = LocalLogCapture(Path("logs"), "hicube-neo-to-influxdb")

print()
print("----- Pfeiffer HiCube Neo -> InfluxDB uploader -----")
print()
print(
    f"Polling interval = {INTERVAL_s} s, "
    f"exception threshold = {EX_THRESHOLD}."
)
print(f"HiCube Neo = {HOST}:{PORT}.")
print(f"Settings file = {SETTINGS_PATH}.")
influxdb_upload_status = "enabled" if INFLUXDB_UPLOAD_ENABLED else "disabled"
local_logging_status = "enabled" if LOCAL_LOGGING_ENABLED else "disabled"
if ARGS.dry_run:
    influxdb_upload_status += " (dry-run)"
    local_logging_status += " (dry-run)"
print(f"InfluxDB upload = {influxdb_upload_status}.")
print(f"Local logging = {local_logging_status}.")
if LOCAL_LOG_CAPTURE is not None:
    print(f"Local stdout log = {LOCAL_LOG_CAPTURE.stdout_path}.")
    print(f"Local stderr log = {LOCAL_LOG_CAPTURE.stderr_path}.")
print()


exit_code = 0
try:
    if AUTH is not None:
        influxdb_options = dict(AUTH["influxdb"])
        INFLUXDB_ORG = influxdb_options["org"]
        INFLUXDB_BUCKET = influxdb_options.pop("bucket")
        INFLUXDB_CLIENT = influxdb_client.InfluxDBClient(**influxdb_options)
        INFLUXDB_WRITE_API = INFLUXDB_CLIENT.write_api(write_options=SYNCHRONOUS)
        print("InfluxDB client initialized.")
        print()

    lifetime_exception_count = 0
    iteration = 1
    next_poll = time.monotonic()

    print("Entering main polling loop...")
    print()

    while not STOP_EVENT.is_set():
        msg_il = f"Iteration {iteration}: "

        try:
            # >>>>> query readings >>>>>

            # One unresolved source failure receives one reconnect and retry.
            try:
                if not HICUBE_NEO_CLIENT.is_connected:
                    HICUBE_NEO_CLIENT.connect()
                sample = HICUBE_NEO_CLIENT.read_sample()
            except Exception as ex:
                log_warn(
                    "Source read failed; replacing the connection before one retry: "
                    f"{type(ex).__name__}: {ex}"
                )
                try:
                    HICUBE_NEO_CLIENT.close()
                except Exception as close_error:
                    log_warn(
                        "Source cleanup failed during recovery; continuing with the "
                        "replacement connection: "
                        f"{type(close_error).__name__}: {close_error}"
                    )
                HICUBE_NEO_CLIENT.connect()
                sample = HICUBE_NEO_CLIENT.read_sample()

            if sample.observed_at.utcoffset() is None:
                raise ValueError("sample.observed_at must be timezone-aware")

            fields_with_missing = {
                "P1 Error Code": sample.p1_error_code,
                "P1 Actual Speed[Hz]": sample.p1_actual_speed_hz,
                "P1 Drive Current[A]": sample.p1_drive_current_a,
                "P1 Pump Operating Hours[h]": sample.p1_pump_operating_hours_h,
                "P1 Drive Voltage[V]": sample.p1_drive_voltage_v,
                "P1 Drive Power[W]": sample.p1_drive_power_w,
                "P1 Pump Cycles": sample.p1_pump_cycles,
                "P1 Pump Bottom Temperature[degC]": (
                    sample.p1_pump_bottom_temperature_deg_c
                ),
                "P2 Error Code": sample.p2_error_code,
                "P2 Actual Speed[Hz]": sample.p2_actual_speed_hz,
                "P2 Drive Current[A]": sample.p2_drive_current_a,
                "P2 Pump Operating Hours[h]": sample.p2_pump_operating_hours_h,
                "P2 Drive Voltage[V]": sample.p2_drive_voltage_v,
                "P2 Drive Power[W]": sample.p2_drive_power_w,
                "P2 Pump Temperature[degC]": sample.p2_pump_temperature_deg_c,
                "G1 Pressure[Torr]": (
                    None
                    if sample.g1_pressure_mbar is None
                    else sample.g1_pressure_mbar * MBAR_TO_TORR
                ),
            }
            fields = {
                name: value
                for name, value in fields_with_missing.items()
                if value is not None
            }
            if not fields:
                raise ValueError("sample contains no writable fields")

            influxdb_record = {
                "measurement": MEASUREMENT,
                "tags": {
                    "Serial number": sample.serial_number,
                },
                "fields": fields,
                "time": sample.observed_at,
            }

            # <<<<< query readings <<<<<

            if INFLUXDB_UPLOAD_ENABLED:
                INFLUXDB_WRITE_API.write(
                    bucket=INFLUXDB_BUCKET,
                    org=INFLUXDB_ORG,
                    record=influxdb_record,
                )
                log(
                    msg_il
                    + f"G1 Pressure={fields['G1 Pressure[Torr]']:.6g} Torr, "
                    + f"P1 Speed={fields['P1 Actual Speed[Hz]']:.6g} Hz, "
                    + f"P1 Error Code={fields.get('P1 Error Code', 'unavailable')}, "
                    + f"P2 Speed={fields['P2 Actual Speed[Hz]']:.6g} Hz, "
                    + f"P2 Error Code={fields.get('P2 Error Code', 'unavailable')}, "
                    + "and more."
                )
            else:
                reason = "dry-run" if ARGS.dry_run else "upload disabled"
                log(msg_il + f"{reason} record, not uploaded: {influxdb_record!r}")
        except Exception as ex:
            # A one-shot command has no later cycle in which to recover.
            if ARGS.once:
                raise
            lifetime_exception_count += 1
            log_error(
                f"Iteration {iteration} failed "
                f"({lifetime_exception_count}/{EX_THRESHOLD} lifetime): "
                f"{type(ex).__name__}: {ex}"
            )
            if lifetime_exception_count >= EX_THRESHOLD:
                raise

        if ARGS.once:
            break

        # Cycle-start deadlines avoid adding acquisition time to every period.
        iteration += 1
        next_poll += INTERVAL_s
        now = time.monotonic()
        if next_poll <= now:
            next_poll = now + INTERVAL_s
        STOP_EVENT.wait(next_poll - now)
except KeyboardInterrupt:
    log_warn("KeyboardInterrupt received.")
    exit_code = 130
except Exception as ex:
    log_error(f"Fatal collector error: {type(ex).__name__}: {ex}")
    exit_code = 1
finally:
    log("Shutting down gracefully...", end=" ")
    try:
        HICUBE_NEO_CLIENT.close()
    except Exception as ex:
        log_warn(f"HiCube Neo cleanup failed: {type(ex).__name__}: {ex}")
    try:
        if INFLUXDB_CLIENT is not None:
            INFLUXDB_CLIENT.close()
    except Exception as ex:
        log_warn(f"InfluxDB client cleanup failed: {type(ex).__name__}: {ex}")
    print("Done")
    if LOCAL_LOG_CAPTURE is not None:
        LOCAL_LOG_CAPTURE.close()

if exit_code:
    raise SystemExit(exit_code)
