"""Small file helpers shared by the users and keys stores.

Credentials files are rewritten whole and atomically (temp file in the same folder, fsync, rename), so
a crash never leaves a half-written file that would lock everybody out or, worse, parse into
something unexpected. Reads are size-capped so a planted huge file cannot exhaust memory.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


MAX_STORE_BYTES = 5 * 1024 * 1024
FileStamp = tuple[int, int]


class StoreFileError(ValueError):
    """A users or keys file exists but cannot be read or does not have the expected shape."""


def file_stamp(path: Path) -> FileStamp | None:
    """(mtime_ns, size) of a file, or None when it does not exist. Used to notice changes by the CLI."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


@contextlib.contextmanager
def file_lock(path: Path, timeout_s: float) -> Iterator[None]:
    """Hold an exclusive lock between processes on `path` (an empty file kept for this purpose). The
    system releases it when the process ends, so a crash cannot leave it behind. TimeoutError when
    another process keeps it for longer than `timeout_s`."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                _try_lock(fd)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"{path.name} is locked by another process") from None
                time.sleep(0.005)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def read_json_file(path: Path, max_bytes: int = MAX_STORE_BYTES) -> Any | None:
    """Parsed JSON, or None when the file does not exist. Anything else unreadable is a StoreFileError."""
    try:
        with path.open("rb") as fh:
            raw = fh.read(max_bytes + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StoreFileError(f"cannot read {path.name}: {type(exc).__name__}") from exc
    if len(raw) > max_bytes:
        raise StoreFileError(f"{path.name} is larger than {max_bytes} bytes")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StoreFileError(f"{path.name} is not valid UTF-8 JSON") from exc


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON to `path` atomically with owner-only permissions where the OS supports them."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    payload = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    with contextlib.suppress(OSError):
        path.chmod(0o600)
