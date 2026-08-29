"""Test the direct historical pressure CSV uploader script offline."""

from __future__ import annotations

import ast
import builtins
import csv
import runpy
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import influxdb_client
import pytest
from asyncua import ua
from influxdb_client.client.write_api import SYNCHRONOUS

SCRIPT_PATH = Path(__file__).with_name("upload_csv.py")
CSV_HEADER = (
    "PrimaryKey",
    "DataType",
    "Value",
    "StatusCode",
    "SourceTimeStamp",
    "ServerTimeStamp",
)


def csv_row(**overrides: str) -> dict[str, str]:
    """Build one representative UaExpert pressure-export row."""

    row = {
        "PrimaryKey": "1",
        "DataType": "0x000a",
        "Value": "1.0",
        "StatusCode": "0x00000000",
        "SourceTimeStamp": "2026-08-27T18:45:05.776Z",
        "ServerTimeStamp": "2026-08-27T18:45:05.776Z",
    }
    row.update(overrides)
    return row


def write_csv(
    path: Path,
    rows: Sequence[Mapping[str, str]],
    *,
    header: Sequence[str] = CSV_HEADER,
) -> Path:
    """Write a synthetic UaExpert CSV fixture with the selected header."""

    with path.open("w", encoding="utf-8", newline="") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(header)
        for row in rows:
            writer.writerow([row.get(column, "") for column in header])
    return path


def write_auth(tmp_path: Path) -> None:
    """Write nonsecret synthetic InfluxDB options for an upload test."""

    auth_path = tmp_path / "imaq-secret" / "auth.toml"
    auth_path.parent.mkdir()
    auth_path.write_text(
        """
[influxdb]
url = "http://influxdb.example:8086"
token = "<SYNTHETIC_TEST_TOKEN>"
org = "lab"
bucket = "devices"
verify_ssl = false
""".strip(),
        encoding="utf-8",
    )


class FakeWriteAPI:
    """Capture records-array writes or fail one selected request."""

    def __init__(
        self,
        *,
        error: Exception | None = None,
        error_on_call: int = 1,
    ) -> None:
        """Initialize captured calls and one optional failing call number."""

        self.error = error
        self.error_on_call = error_on_call
        self.calls: list[dict[str, object]] = []

    def write(self, *, bucket: str, org: str, record: object) -> None:
        """Capture the complete call before optionally raising."""

        self.calls.append({"bucket": bucket, "org": org, "record": record})
        if self.error is not None and len(self.calls) == self.error_on_call:
            raise self.error


class FakeInfluxClient:
    """Expose a synchronous fake write boundary and cleanup state."""

    def __init__(self, options: dict[str, object], write_api: FakeWriteAPI) -> None:
        """Store client options and the supplied fake API."""

        self.options = options
        self.api = write_api
        self.write_options: object | None = None
        self.close_count = 0

    def write_api(self, *, write_options: object) -> FakeWriteAPI:
        """Capture synchronous configuration and return the fake API."""

        self.write_options = write_options
        return self.api

    def close(self) -> None:
        """Record client cleanup."""

        self.close_count += 1


def use_fake_influx(
    monkeypatch: pytest.MonkeyPatch,
    write_api: FakeWriteAPI,
) -> list[FakeInfluxClient]:
    """Replace InfluxDB construction and retain created clients."""

    created: list[FakeInfluxClient] = []

    def factory(**options: object) -> FakeInfluxClient:
        client = FakeInfluxClient(options, write_api)
        created.append(client)
        return client

    monkeypatch.setattr(influxdb_client, "InfluxDBClient", factory)
    return created


def run_script(
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
) -> tuple[int, dict[str, object]]:
    """Execute the production file and capture its process-style exit result."""

    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH), *arguments])
    try:
        namespace: dict[str, object] = runpy.run_path(
            str(SCRIPT_PATH), run_name="__main__"
        )
    except SystemExit as error:
        assert isinstance(error.code, int)
        return error.code, {}
    return 0, namespace


def test_uploader_is_a_direct_sequential_script() -> None:
    """Keep production orchestration free of functions, classes, and a main guard."""

    source = SCRIPT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert not any(
        isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        for node in ast.walk(tree)
    )
    assert "if __name__" not in source


def test_script_builds_one_exact_records_array(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Aggregate files, normalize UTC, convert hPa, and accept Good info bits."""

    first_path = write_csv(
        tmp_path / "first.csv",
        [
            csv_row(
                PrimaryKey="\0" * 75 + "1",
                Value="1013.25",
                SourceTimeStamp="2026-08-27T03:00:00-05:00",
                ServerTimeStamp="2026-08-27T08:00:01Z",
            )
        ],
    )
    second_path = write_csv(
        tmp_path / "second.csv",
        [
            csv_row(
                Value="2.4e-7",
                StatusCode="0x00000480",
                SourceTimeStamp="2026-08-27T09:00:00Z",
                ServerTimeStamp="2026-08-27T09:00:02Z",
            )
        ],
    )

    exit_code, namespace = run_script(
        monkeypatch,
        [str(first_path), str(second_path), "-SN", "SN123456", "--dry-run"],
    )

    assert exit_code == 0
    assert namespace["INFLUXDB_RECORDS"] == [
        {
            "measurement": "pfeiffer_hicube_neo",
            "tags": {"Serial number": "SN123456"},
            "fields": {"G1 Pressure[Torr]": pytest.approx(760.0)},
            "time": datetime(2026, 8, 27, 8, tzinfo=UTC),
        },
        {
            "measurement": "pfeiffer_hicube_neo",
            "tags": {"Serial number": "SN123456"},
            "fields": {"G1 Pressure[Torr]": pytest.approx(2.4e-7 * 760.0 / 1013.25)},
            "time": datetime(2026, 8, 27, 9, tzinfo=UTC),
        },
    ]
    assert namespace["CSV_PATHS"] == [first_path.resolve(), second_path.resolve()]
    assert namespace["MINIMUM_PRESSURE_hPa"] == 2.4e-7
    assert namespace["MAXIMUM_PRESSURE_hPa"] == 1013.25
    assert namespace["GOOD_STATUS_WITH_INFO_COUNT"] == 1


def test_import_schema_is_locked_to_main_relay_contract() -> None:
    """Make future live-schema migrations update the historical importer too."""

    upload_source = SCRIPT_PATH.read_text(encoding="utf-8")
    main_source = SCRIPT_PATH.with_name("main.py").read_text(encoding="utf-8")

    for expected in (
        'MEASUREMENT = "pfeiffer_hicube_neo"',
        'SERIAL_TAG = "Serial number"',
        'PRESSURE_FIELD = "G1 Pressure[Torr]"',
        "HPA_TO_TORR = 760.0 / 1013.25",
    ):
        assert expected in upload_source
    assert 'MEASUREMENT = "pfeiffer_hicube_neo"' in main_source
    assert '"Serial number"' in main_source
    assert '"G1 Pressure[Torr]"' in main_source
    assert "760.0 / 1013.25" in main_source


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"DataType": "0x000b"}, "DataType must be OPC UA Float"),
        (
            {"StatusCode": f"{ua.StatusCodes.UncertainLastUsableValue:#010x}"},
            "is not Good quality",
        ),
        ({"Value": "not-a-number"}, "Value is not numeric pressure"),
        ({"Value": "nan"}, "Value must be finite nonnegative pressure"),
        ({"Value": "-1"}, "Value must be finite nonnegative pressure"),
        (
            {"SourceTimeStamp": "2026-08-27T18:45:05.776"},
            "SourceTimeStamp must include a UTC offset",
        ),
        (
            {"ServerTimeStamp": "not-a-timestamp"},
            "ServerTimeStamp is not a valid ISO 8601 timestamp",
        ),
    ],
)
def test_invalid_rows_fail_with_line_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    overrides: dict[str, str],
    message: str,
) -> None:
    """Reject malformed source data before credentials or writes are possible."""

    path = write_csv(tmp_path / "bad.csv", [csv_row(**overrides)])

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), "-SN", "SN123456", "--dry-run"],
    )

    assert exit_code == 1
    error = capsys.readouterr().err
    assert f"{path.resolve()}:2:" in error
    assert message in error


@pytest.mark.parametrize(
    "header",
    [
        CSV_HEADER[:-1],
        (*CSV_HEADER, "Unexpected"),
        (
            "PrimaryKey",
            "DataType",
            "Value",
            "Value",
            "SourceTimeStamp",
            "ServerTimeStamp",
        ),
    ],
)
def test_header_must_match_exact_export_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    header: tuple[str, ...],
) -> None:
    """Reject missing, extra, or duplicate CSV columns."""

    path = write_csv(tmp_path / "bad-header.csv", [csv_row()], header=header)

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), "-SN", "SN123456", "--dry-run"],
    )

    assert exit_code == 1


def test_duplicate_timestamps_across_files_fail_before_upload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Prevent two input rows from silently targeting the same series point."""

    first = write_csv(tmp_path / "first.csv", [csv_row(Value="1")])
    second = write_csv(tmp_path / "second.csv", [csv_row(Value="2")])

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(first), str(second), "-SN", "SN123456", "--dry-run"],
    )

    assert exit_code == 1
    assert "duplicates the point" in capsys.readouterr().err


def test_empty_csv_fails_before_upload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Do not issue an empty InfluxDB request."""

    path = write_csv(tmp_path / "empty.csv", [])

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), "-SN", "SN123456", "--dry-run"],
    )

    assert exit_code == 1


@pytest.mark.parametrize("serial_option", ["-SN", "--serial-number"])
def test_serial_cli_aliases_skip_stdin_and_dry_run_is_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    serial_option: str,
) -> None:
    """Support both serial options without credentials or Influx construction."""

    path = write_csv(tmp_path / "one.csv", [csv_row()])

    def fail_input(_prompt: str) -> str:
        raise AssertionError("serial option unexpectedly prompted")

    def fail_influx(**_options: object) -> object:
        raise AssertionError("dry-run constructed InfluxDB")

    monkeypatch.setattr(builtins, "input", fail_input)
    monkeypatch.setattr(influxdb_client, "InfluxDBClient", fail_influx)

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), serial_option, "SN123456", "--dry-run"],
    )

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "Validated 1 record(s) from 1 file(s)." in output
    assert "Prepared records dictionary array length = 1" in output
    assert "credentials were not loaded and no data was uploaded" in output
    assert "SN123456" not in output
    assert len(output) < 1500


def test_missing_serial_prompts_once_and_strips_stdin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use one stripped stdin response when no serial option is present."""

    path = write_csv(tmp_path / "one.csv", [csv_row()])
    prompts: list[str] = []

    def prompt(text: str) -> str:
        prompts.append(text)
        return "  SN123456  "

    monkeypatch.setattr(builtins, "input", prompt)

    exit_code, namespace = run_script(monkeypatch, [str(path), "--dry-run"])

    assert exit_code == 0
    assert prompts == ["P1/TC 80 serial number: "]
    assert namespace["SERIAL_NUMBER"] == "SN123456"


@pytest.mark.parametrize("stdin_result", ["", "   ", EOFError()])
def test_blank_or_missing_stdin_serial_exits_before_file_access(
    monkeypatch: pytest.MonkeyPatch,
    stdin_result: str | EOFError,
) -> None:
    """Tell noninteractive callers to provide the serial option."""

    def prompt(_text: str) -> str:
        if isinstance(stdin_result, EOFError):
            raise stdin_result
        return stdin_result

    monkeypatch.setattr(builtins, "input", prompt)

    exit_code, _namespace = run_script(
        monkeypatch,
        ["missing.csv", "--dry-run"],
    )

    assert exit_code == 2


def test_help_does_not_prompt_for_serial(monkeypatch: pytest.MonkeyPatch) -> None:
    """Show CLI guidance before any stdin or external action."""

    def fail_input(_prompt: str) -> str:
        raise AssertionError("--help prompted for a serial")

    monkeypatch.setattr(builtins, "input", fail_input)

    exit_code, _namespace = run_script(monkeypatch, ["--help"])

    assert exit_code == 0


def test_at_once_uses_one_complete_synchronous_records_array_without_progress(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep one explicit whole-array write path without batch progress."""

    path = write_csv(
        tmp_path / "two.csv",
        [
            csv_row(Value="1"),
            csv_row(
                Value="2",
                SourceTimeStamp="2026-08-27T18:45:06Z",
                ServerTimeStamp="2026-08-27T18:45:06Z",
            ),
        ],
    )
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    write_api = FakeWriteAPI()
    created = use_fake_influx(monkeypatch, write_api)

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), "-SN", " SN123456 ", "--at-once"],
    )

    assert exit_code == 0
    assert len(created) == 1
    assert created[0].options == {
        "url": "http://influxdb.example:8086",
        "token": "<SYNTHETIC_TEST_TOKEN>",
        "org": "lab",
        "verify_ssl": False,
    }
    assert created[0].write_options is SYNCHRONOUS
    assert created[0].close_count == 1
    assert len(write_api.calls) == 1
    assert write_api.calls[0]["bucket"] == "devices"
    assert write_api.calls[0]["org"] == "lab"
    records = write_api.calls[0]["record"]
    assert isinstance(records, list)
    assert len(records) == 2
    assert all(record["tags"] == {"Serial number": "SN123456"} for record in records)
    output = capsys.readouterr().out
    assert "Uploading 2 pressure record(s)..." in output
    assert output.rstrip().endswith("Done.")
    assert "\r[" not in output


def test_default_batch_size_writes_100_records_and_reports_i_over_n(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Write 100 records per default batch and never display a percentage."""

    base_time = datetime(2026, 8, 27, 18, 45, tzinfo=UTC)
    rows = []
    for index in range(205):
        timestamp = (base_time + timedelta(seconds=index)).isoformat()
        rows.append(
            csv_row(
                Value=str(index + 1),
                SourceTimeStamp=timestamp,
                ServerTimeStamp=timestamp,
            )
        )
    path = write_csv(tmp_path / "many.csv", rows)
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    write_api = FakeWriteAPI()
    created = use_fake_influx(monkeypatch, write_api)

    exit_code, namespace = run_script(
        monkeypatch,
        [str(path), "-SN", "SN123456"],
    )

    assert exit_code == 0
    assert [len(call["record"]) for call in write_api.calls] == [100, 100, 5]
    assert namespace["BATCH_SIZE"] == 100
    assert namespace["UPLOADED_COUNT"] == 205
    assert namespace["SUCCESSFUL_BATCH_COUNT"] == 3
    assert created[0].close_count == 1
    output = capsys.readouterr().out
    assert "Uploading 205 pressure record(s)..." in output
    assert "0/205" in output
    assert "100/205" in output
    assert "200/205" in output
    assert "205/205" in output
    assert "%" not in output


def test_custom_batch_size_controls_write_and_progress_checkpoints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Honor a positive operator-selected records-per-request value."""

    path = write_csv(
        tmp_path / "five.csv",
        [
            csv_row(
                Value=str(index + 1),
                SourceTimeStamp=f"2026-08-27T18:45:0{index}Z",
                ServerTimeStamp=f"2026-08-27T18:45:0{index}Z",
            )
            for index in range(5)
        ],
    )
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    write_api = FakeWriteAPI()
    use_fake_influx(monkeypatch, write_api)

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), "-SN", "SN123456", "--batch-size", "2"],
    )

    assert exit_code == 0
    assert [len(call["record"]) for call in write_api.calls] == [2, 2, 1]
    output = capsys.readouterr().out
    assert "2/5" in output
    assert "4/5" in output
    assert "5/5" in output


@pytest.mark.parametrize(
    "upload_options",
    [
        ["--batch-size", "0"],
        ["--batch-size", "-1"],
        ["--batch-size", "100", "--at-once"],
    ],
)
def test_invalid_or_conflicting_upload_modes_exit_before_file_access(
    monkeypatch: pytest.MonkeyPatch,
    upload_options: list[str],
) -> None:
    """Reject invalid batch controls through the CLI before external work."""

    exit_code, _namespace = run_script(
        monkeypatch,
        ["missing.csv", "-SN", "SN123456", *upload_options],
    )

    assert exit_code == 2


def test_write_failure_is_not_retried_and_client_is_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Leave an ambiguous failed bulk request for operator review, not retry."""

    path = write_csv(tmp_path / "one.csv", [csv_row()])
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    write_api = FakeWriteAPI(error=RuntimeError("write failed"))
    created = use_fake_influx(monkeypatch, write_api)

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), "-SN", "SN123456"],
    )

    assert exit_code == 1
    assert len(write_api.calls) == 1
    assert created[0].close_count == 1
    assert "after 0/1 confirmed record(s)" in capsys.readouterr().err


def test_later_batch_failure_reports_confirmed_partial_upload_without_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Expose confirmed prior batches and leave the failed request unretried."""

    path = write_csv(
        tmp_path / "five.csv",
        [
            csv_row(
                Value=str(index + 1),
                SourceTimeStamp=f"2026-08-27T18:45:0{index}Z",
                ServerTimeStamp=f"2026-08-27T18:45:0{index}Z",
            )
            for index in range(5)
        ],
    )
    write_auth(tmp_path)
    monkeypatch.chdir(tmp_path)
    write_api = FakeWriteAPI(
        error=RuntimeError("second batch failed"),
        error_on_call=2,
    )
    created = use_fake_influx(monkeypatch, write_api)

    exit_code, _namespace = run_script(
        monkeypatch,
        [str(path), "-SN", "SN123456", "--batch-size", "2"],
    )

    assert exit_code == 1
    assert len(write_api.calls) == 2
    assert created[0].close_count == 1
    captured = capsys.readouterr()
    assert "2/5" in captured.out
    assert "after 2/5 confirmed record(s)" in captured.err
    assert "current request outcome may be ambiguous" in captured.err
