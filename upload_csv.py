"""Batch-upload historical UaExpert G1 pressure CSV exports to InfluxDB.

The CSV files do not contain the P1/TC 80 serial number required by the
deployed InfluxDB schema. Supply it with ``-SN``/``--serial-number`` or enter it
at the stdin prompt. Every row becomes one pressure-only historical point in a
records dictionary array. Uploads use bounded synchronous batches by default;
``--at-once`` sends the complete array in one request. No upload is retried.
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import influxdb_client
from asyncua import ua
from influxdb_client.client.write_api import SYNCHRONOUS

# >>>>> fixed import and InfluxDB contract >>>>>

MEASUREMENT = "pfeiffer_hicube_neo"
SERIAL_TAG = "Serial number"
PRESSURE_FIELD = "G1 Pressure[Torr]"
HPA_TO_TORR = 760.0 / 1013.25
AUTH_PATH = Path("imaq-secret/auth.toml")
DEFAULT_BATCH_SIZE = 100
PROGRESS_BAR_WIDTH = 40

CSV_HEADER = (
    "PrimaryKey",
    "DataType",
    "Value",
    "StatusCode",
    "SourceTimeStamp",
    "ServerTimeStamp",
)
OPC_UA_FLOAT_DATA_TYPE = 0x000A
UINT32_MAX = 0xFFFFFFFF

# <<<<< fixed import and InfluxDB contract <<<<<


# >>>>> command line and device identity >>>>>

PARSER = argparse.ArgumentParser(
    description=(
        "Validate UaExpert G1 pressure CSV exports and prepare or upload one "
        "InfluxDB records dictionary array."
    )
)
PARSER.add_argument(
    "csv_files",
    nargs="+",
    type=Path,
    help="one or more UaExpert pressure CSV files",
)
PARSER.add_argument(
    "-SN",
    "--serial-number",
    help="P1/TC 80 serial tag; prompt on stdin when omitted",
)
PARSER.add_argument(
    "--dry-run",
    action="store_true",
    help="validate and summarize records without loading credentials or uploading",
)
UPLOAD_MODE_GROUP = PARSER.add_mutually_exclusive_group()
UPLOAD_MODE_GROUP.add_argument(
    "--batch-size",
    type=int,
    metavar="N",
    help=f"records per synchronous write (default: {DEFAULT_BATCH_SIZE})",
)
UPLOAD_MODE_GROUP.add_argument(
    "--at-once",
    action="store_true",
    help="write the complete records array once without a progress bar",
)
ARGS = PARSER.parse_args()

BATCH_SIZE = DEFAULT_BATCH_SIZE if ARGS.batch_size is None else ARGS.batch_size
if BATCH_SIZE <= 0:
    PARSER.error("--batch-size must be positive")

# UaExpert exports do not carry the device identity used by the deployed tag.
# One explicit serial therefore applies to every selected file and prepared point.
SERIAL_NUMBER = ARGS.serial_number
if SERIAL_NUMBER is None:
    try:
        SERIAL_NUMBER = input("P1/TC 80 serial number: ")
    except EOFError:
        PARSER.error(
            "serial number input ended; pass -SN/--serial-number for noninteractive use"
        )
SERIAL_NUMBER = SERIAL_NUMBER.strip()
if not SERIAL_NUMBER:
    PARSER.error("serial number must not be empty")

# <<<<< command line and device identity <<<<<


# >>>>> validate CSVs and prepare the records dictionary array >>>>>

INFLUXDB_RECORDS: list[dict[str, object]] = []
CSV_PATHS: list[Path] = []
SEEN_TIMES: dict[datetime, tuple[Path, int]] = {}
FIRST_TIME: datetime | None = None
LAST_TIME: datetime | None = None
MINIMUM_PRESSURE_hPa: float | None = None
MAXIMUM_PRESSURE_hPa: float | None = None
GOOD_STATUS_WITH_INFO_COUNT = 0

# Validate the complete input selection before credentials are opened or an
# InfluxDB client is constructed. A bad later file cannot cause a partial upload.
try:
    for SUPPLIED_PATH in ARGS.csv_files:
        CSV_PATH = SUPPLIED_PATH.expanduser().resolve()
        CSV_PATHS.append(CSV_PATH)
        try:
            CSV_FILE = CSV_PATH.open("r", encoding="utf-8-sig", newline="")
        except OSError as error:
            raise ValueError(
                f"could not open {CSV_PATH}: {type(error).__name__}: {error}"
            ) from error

        with CSV_FILE:
            READER = csv.DictReader(CSV_FILE)
            ACTUAL_HEADER = tuple(READER.fieldnames or ())
            if ACTUAL_HEADER != CSV_HEADER:
                EXPECTED_HEADER_TEXT = ",".join(CSV_HEADER)
                ACTUAL_HEADER_TEXT = (
                    ",".join(ACTUAL_HEADER) if ACTUAL_HEADER else "<missing>"
                )
                raise ValueError(
                    f"{CSV_PATH}:1: unexpected CSV header; expected "
                    f"{EXPECTED_HEADER_TEXT!r}, received {ACTUAL_HEADER_TEXT!r}"
                )

            for LINE_NUMBER, ROW in enumerate(READER, start=2):
                if None in ROW or any(ROW[COLUMN] is None for COLUMN in CSV_HEADER):
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: row has missing or extra cells"
                    )

                # PrimaryKey is opaque UaExpert bookkeeping. It is deliberately
                # ignored rather than promoted into the stable InfluxDB schema.
                try:
                    DATA_TYPE = int(ROW["DataType"].strip(), 0)
                except ValueError as error:
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: DataType is not an integer"
                    ) from error
                if not 0 <= DATA_TYPE <= UINT32_MAX:
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: DataType is outside uint32 range"
                    )
                if DATA_TYPE != OPC_UA_FLOAT_DATA_TYPE:
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: DataType must be OPC UA Float "
                        "(0x000a)"
                    )

                try:
                    STATUS_VALUE = int(ROW["StatusCode"].strip(), 0)
                except ValueError as error:
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: StatusCode is not an integer"
                    ) from error
                if not 0 <= STATUS_VALUE <= UINT32_MAX:
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: StatusCode is outside uint32 range"
                    )
                STATUS = ua.StatusCode(STATUS_VALUE)
                if not STATUS.is_good():
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: StatusCode "
                        f"{ROW['StatusCode']!r} is not Good quality"
                    )
                # Good severity with OPC UA information bits is valid data, but
                # count it so the dry-run review does not hide the distinction.
                if STATUS_VALUE != ua.StatusCodes.Good:
                    GOOD_STATUS_WITH_INFO_COUNT += 1

                try:
                    PRESSURE_hPa = float(ROW["Value"].strip())
                except ValueError as error:
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: Value is not numeric pressure"
                    ) from error
                if not math.isfinite(PRESSURE_hPa) or PRESSURE_hPa < 0:
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: Value must be finite "
                        "nonnegative pressure"
                    )

                # Both timestamps must be well formed. SourceTimeStamp represents
                # the historical observation; ServerTimeStamp is validation-only.
                PARSED_TIMESTAMPS: dict[str, datetime] = {}
                for TIMESTAMP_COLUMN in ("SourceTimeStamp", "ServerTimeStamp"):
                    TIMESTAMP_TEXT = ROW[TIMESTAMP_COLUMN].strip()
                    if TIMESTAMP_TEXT.endswith(("Z", "z")):
                        TIMESTAMP_TEXT = TIMESTAMP_TEXT[:-1] + "+00:00"
                    try:
                        TIMESTAMP = datetime.fromisoformat(TIMESTAMP_TEXT)
                    except ValueError as error:
                        raise ValueError(
                            f"{CSV_PATH}:{LINE_NUMBER}: {TIMESTAMP_COLUMN} is not "
                            "a valid ISO 8601 timestamp"
                        ) from error
                    if TIMESTAMP.utcoffset() is None:
                        raise ValueError(
                            f"{CSV_PATH}:{LINE_NUMBER}: {TIMESTAMP_COLUMN} must "
                            "include a UTC offset"
                        )
                    PARSED_TIMESTAMPS[TIMESTAMP_COLUMN] = TIMESTAMP.astimezone(UTC)

                OBSERVED_AT = PARSED_TIMESTAMPS["SourceTimeStamp"]
                PREVIOUS = SEEN_TIMES.get(OBSERVED_AT)
                if PREVIOUS is not None:
                    PREVIOUS_PATH, PREVIOUS_LINE = PREVIOUS
                    raise ValueError(
                        f"{CSV_PATH}:{LINE_NUMBER}: SourceTimeStamp duplicates the "
                        "point already prepared from "
                        f"{PREVIOUS_PATH}:{PREVIOUS_LINE}"
                    )
                # Reject collisions across all files because the points share the
                # same measurement, serial tag, field, and normalized timestamp.
                SEEN_TIMES[OBSERVED_AT] = (CSV_PATH, LINE_NUMBER)

                # Historical rows are intentionally pressure-only. Do not invent
                # current pump fields that are absent from the CSV export.
                INFLUXDB_RECORDS.append(
                    {
                        "measurement": MEASUREMENT,
                        "tags": {SERIAL_TAG: SERIAL_NUMBER},
                        "fields": {PRESSURE_FIELD: PRESSURE_hPa * HPA_TO_TORR},
                        "time": OBSERVED_AT,
                    }
                )

                if FIRST_TIME is None or OBSERVED_AT < FIRST_TIME:
                    FIRST_TIME = OBSERVED_AT
                if LAST_TIME is None or OBSERVED_AT > LAST_TIME:
                    LAST_TIME = OBSERVED_AT
                if MINIMUM_PRESSURE_hPa is None or PRESSURE_hPa < MINIMUM_PRESSURE_hPa:
                    MINIMUM_PRESSURE_hPa = PRESSURE_hPa
                if MAXIMUM_PRESSURE_hPa is None or PRESSURE_hPa > MAXIMUM_PRESSURE_hPa:
                    MAXIMUM_PRESSURE_hPa = PRESSURE_hPa
except (OSError, UnicodeError, csv.Error, ValueError) as error:
    print(f"CSV validation failed: {error}", file=sys.stderr)
    raise SystemExit(1) from None

if not INFLUXDB_RECORDS:
    print(
        "CSV validation failed: input CSV files contain no data rows", file=sys.stderr
    )
    raise SystemExit(1)

assert FIRST_TIME is not None
assert LAST_TIME is not None
assert MINIMUM_PRESSURE_hPa is not None
assert MAXIMUM_PRESSURE_hPa is not None

# <<<<< validate CSVs and prepare the records dictionary array <<<<<


# >>>>> bounded review summary >>>>>

print(f"Validated {len(INFLUXDB_RECORDS)} record(s) from {len(CSV_PATHS)} file(s).")
print(f"Measurement = {MEASUREMENT}")
print(f"Tag = {SERIAL_TAG} (provided separately; value not printed)")
print(f"Field = {PRESSURE_FIELD} (float; CSV hPa converted to Torr)")
print("Point time = CSV SourceTimeStamp normalized to aware UTC")
print(f"Source time range = {FIRST_TIME.isoformat()} through {LAST_TIME.isoformat()}")
print(
    f"CSV pressure range = {MINIMUM_PRESSURE_hPa:.12g} through "
    f"{MAXIMUM_PRESSURE_hPa:.12g} hPa"
)
print(
    "InfluxDB pressure range = "
    f"{MINIMUM_PRESSURE_hPa * HPA_TO_TORR:.12g} through "
    f"{MAXIMUM_PRESSURE_hPa * HPA_TO_TORR:.12g} Torr"
)
print(
    f"Good-quality rows with nonzero OPC UA info bits = {GOOD_STATUS_WITH_INFO_COUNT}"
)
print(f"Prepared records dictionary array length = {len(INFLUXDB_RECORDS)}")
if ARGS.at_once:
    print("Upload mode = at once (one request; no progress bar)")
else:
    print(f"Upload mode = batches of up to {BATCH_SIZE} record(s)")

# <<<<< bounded review summary <<<<<


# >>>>> optional synchronous batch upload >>>>>

INFLUXDB_CLIENT = None
EXIT_CODE = 0
TOTAL_RECORDS = len(INFLUXDB_RECORDS)
UPLOADED_COUNT = 0
SUCCESSFUL_BATCH_COUNT = 0
PROGRESS_ACTIVE = False
WRITE_ATTEMPTED = False
if ARGS.dry_run:
    # Keep review mode isolated from both credentials and external side effects.
    print("Dry-run complete; credentials were not loaded and no data was uploaded.")
else:
    try:
        with AUTH_PATH.open("rb") as AUTH_FILE:
            AUTH = tomllib.load(AUTH_FILE)

        INFLUXDB_OPTIONS = dict(AUTH["influxdb"])
        INFLUXDB_ORG = INFLUXDB_OPTIONS["org"]
        INFLUXDB_BUCKET = INFLUXDB_OPTIONS.pop("bucket")
        INFLUXDB_CLIENT = influxdb_client.InfluxDBClient(**INFLUXDB_OPTIONS)
        INFLUXDB_WRITE_API = INFLUXDB_CLIENT.write_api(write_options=SYNCHRONOUS)

        print(f"Uploading {TOTAL_RECORDS} pressure record(s)...")
        if ARGS.at_once:
            # Preserve a true one-request path for operators who explicitly choose
            # it. There is no progress bar because the write has no checkpoints.
            WRITE_ATTEMPTED = True
            INFLUXDB_WRITE_API.write(
                bucket=INFLUXDB_BUCKET,
                org=INFLUXDB_ORG,
                record=INFLUXDB_RECORDS,
            )
            WRITE_ATTEMPTED = False
            UPLOADED_COUNT = TOTAL_RECORDS
            SUCCESSFUL_BATCH_COUNT = 1
        else:
            # Update progress only after each synchronous batch returns. The
            # displayed i/N is therefore the confirmed completed-record count.
            PROGRESS_ACTIVE = True
            print(
                f"[{'-' * PROGRESS_BAR_WIDTH}] 0/{TOTAL_RECORDS}",
                end="",
                flush=True,
            )
            for BATCH_START in range(0, TOTAL_RECORDS, BATCH_SIZE):
                BATCH_END = min(BATCH_START + BATCH_SIZE, TOTAL_RECORDS)
                WRITE_ATTEMPTED = True
                INFLUXDB_WRITE_API.write(
                    bucket=INFLUXDB_BUCKET,
                    org=INFLUXDB_ORG,
                    record=INFLUXDB_RECORDS[BATCH_START:BATCH_END],
                )
                WRITE_ATTEMPTED = False
                UPLOADED_COUNT = BATCH_END
                SUCCESSFUL_BATCH_COUNT += 1

                FILLED_WIDTH = UPLOADED_COUNT * PROGRESS_BAR_WIDTH // TOTAL_RECORDS
                PROGRESS_BAR = "#" * FILLED_WIDTH + "-" * (
                    PROGRESS_BAR_WIDTH - FILLED_WIDTH
                )
                print(
                    f"\r[{PROGRESS_BAR}] {UPLOADED_COUNT}/{TOTAL_RECORDS}",
                    end="",
                    flush=True,
                )
            print()
            PROGRESS_ACTIVE = False
    except KeyboardInterrupt:
        if PROGRESS_ACTIVE:
            print()
            PROGRESS_ACTIVE = False
        AMBIGUITY = (
            " The current request outcome may be ambiguous." if WRITE_ATTEMPTED else ""
        )
        print(
            f"Upload interrupted after {UPLOADED_COUNT}/{TOTAL_RECORDS} confirmed "
            f"record(s).{AMBIGUITY}",
            file=sys.stderr,
        )
        EXIT_CODE = 130
    except Exception as error:
        if PROGRESS_ACTIVE:
            print()
            PROGRESS_ACTIVE = False
        FAILURE_CONTEXT = (
            "; the current request outcome may be ambiguous and was not retried"
            if WRITE_ATTEMPTED
            else " without an automatic retry"
        )
        print(
            f"InfluxDB upload failed after {UPLOADED_COUNT}/{TOTAL_RECORDS} "
            f"confirmed record(s){FAILURE_CONTEXT}: "
            f"{type(error).__name__}: {error}",
            file=sys.stderr,
        )
        EXIT_CODE = 1
    finally:
        # Cleanup is attempted for success, failure, and interruption alike.
        if INFLUXDB_CLIENT is not None:
            try:
                INFLUXDB_CLIENT.close()
            except Exception as error:
                print(
                    f"InfluxDB client cleanup failed: {type(error).__name__}: {error}",
                    file=sys.stderr,
                )
                if EXIT_CODE == 0:
                    EXIT_CODE = 1

    if EXIT_CODE == 0:
        print("Done.")

if EXIT_CODE:
    raise SystemExit(EXIT_CODE)

# <<<<< optional synchronous batch upload <<<<<
