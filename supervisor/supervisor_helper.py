"""Small stdout/stderr helpers for Supervisor and optional local capture."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO


class _TeeTextIO:
    """Duplicate one text stream to an append-only local log file."""

    def __init__(self, stream: TextIO, log_file: TextIO) -> None:
        self._stream = stream
        self._log_file = log_file

    def write(self, text: str) -> int:
        self._log_file.write(text)
        return self._stream.write(text)

    def flush(self) -> None:
        self._stream.flush()
        self._log_file.flush()

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)


class LocalLogCapture:
    """Tee process stdout and stderr to separate append-only local files.

    Construction creates the destination directory, opens both UTF-8 files,
    and installs stream proxies while preserving the live terminal streams.
    ``close()`` restores those streams and releases both files; repeated close
    calls are safe.
    """

    def __init__(self, directory: Path, stem: str) -> None:
        """Start capturing to ``<stem>_out.log`` and ``<stem>_err.log``."""

        directory.mkdir(parents=True, exist_ok=True)
        self.stdout_path = directory / f"{stem}_out.log"
        self.stderr_path = directory / f"{stem}_err.log"
        self._streams = (sys.stdout, sys.stderr)
        stdout_file = self.stdout_path.open("a", encoding="utf-8", buffering=1)
        try:
            stderr_file = self.stderr_path.open("a", encoding="utf-8", buffering=1)
        except Exception:
            stdout_file.close()
            raise
        self._files = (stdout_file, stderr_file)
        self._tees = (
            _TeeTextIO(self._streams[0], self._files[0]),
            _TeeTextIO(self._streams[1], self._files[1]),
        )
        self._closed = False
        sys.stdout, sys.stderr = self._tees

    def close(self) -> None:
        """Restore live streams and close both local files."""

        if self._closed:
            return
        sys.stdout, sys.stderr = self._streams
        try:
            self._files[0].close()
        finally:
            self._files[1].close()
            self._closed = True


def _prefix() -> str:
    """Return the UTC timestamp prefix used for every Supervisor log line."""

    return datetime.now(UTC).isoformat(timespec="seconds")


def log(message: str, *, end: str | None = "\n") -> None:
    """Write an ordinary timestamped status message to stdout."""

    print(f"{_prefix()} {message}", end=end, flush=True)


def log_warn(message: str) -> None:
    """Write a timestamped recoverable warning to stderr."""

    print(f"{_prefix()} WARNING {message}", file=sys.stderr, flush=True)


def log_error(message: str) -> None:
    """Write a timestamped error message to stderr."""

    print(f"{_prefix()} ERROR {message}", file=sys.stderr, flush=True)
