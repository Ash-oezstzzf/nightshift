"""Append-only, hash-chained audit log (C-10, T-10, T-13, T-14).

One JSON object per line (`contracts.AuditEntry`). Each entry's `hash` is the SHA-256 of the previous
entry's hash followed by the canonical JSON of this entry without `hash`; the first entry chains from
"0" * 64. Editing, deleting or reordering any entry breaks the chain from that point, which `verify()`
reports. Truncating the newest entries, or rewriting the whole file, is not detectable from the file
alone (accepted risk R-03: ship the log to separate storage).

Every append is written with one write call, flushed and fsynced before it returns, and chains from the
last line actually on disk. Reading that line and appending happen under a thread lock and a lock file
next to the log, so the command line tool and the API can write at the same time and still produce one
chain. Any failure raises AuditError, and callers refuse the action they were about to take. A last line
that is partial or does not match its own hash also raises: the log never chains onto damage.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from nightshift.contracts import AuditEntry, AuditOutcome
from nightshift.security._fileio import file_lock
from nightshift.security.logging import get_request_id, redact

GENESIS_HASH = "0" * 64
ACTION_RE = re.compile(r"^[a-z0-9_.]{1,64}\Z")
MAX_LINE_BYTES = 256 * 1024
MAX_TAIL = 10_000
LOCK_TIMEOUT_S = 10.0
_TAIL_CHUNK = 8192
_APPEND_FLAGS = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)


class AuditError(RuntimeError):
    """The audit log could not be written or read. The action that needed the entry must not happen."""


def canonical_json(data: Mapping[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def entry_hash(prev_hash: str, entry_without_hash: Mapping[str, Any]) -> str:
    return hashlib.sha256((prev_hash + canonical_json(entry_without_hash)).encode("utf-8")).hexdigest()


def _hash_ok(entry: AuditEntry) -> bool:
    body = entry.model_dump(mode="json", exclude={"hash"})
    return entry_hash(entry.prev_hash, body) == entry.hash


def _parse_line(line: bytes) -> AuditEntry | None:
    try:
        return AuditEntry.model_validate_json(line)
    except ValidationError:
        return None


def _bounded(text: str | None, limit: int) -> str | None:
    return None if text is None else text[:limit]


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    # -- writing ---------------------------------------------------------------------------------

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        """One writer at a time, across threads and processes."""
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with file_lock(self.path.with_name(self.path.name + ".lock"), LOCK_TIMEOUT_S):
                    yield
            except OSError as exc:
                raise AuditError("the audit log cannot be locked") from exc

    def check_writable(self) -> None:
        """Raise AuditError unless the next append could work: the file opens for appending and its last
        entry is intact. Writes nothing."""
        with self._exclusive():
            self._last_entry()
            try:
                os.close(os.open(self.path, _APPEND_FLAGS, 0o600))
            except OSError as exc:
                raise AuditError("the audit log cannot be written") from exc

    def _last_entry(self) -> AuditEntry | None:
        """The last entry on disk, checked against its own hash; None for an empty or missing file."""
        try:
            with self.path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                if size == 0:
                    return None
                buf = b""
                pos = size
                while pos > 0 and buf.count(b"\n") < 2 and len(buf) <= MAX_LINE_BYTES:
                    step = min(_TAIL_CHUNK, pos)
                    pos -= step
                    fh.seek(pos)
                    buf = fh.read(step) + buf
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise AuditError("the audit log cannot be read") from exc
        if not buf.endswith(b"\n"):
            raise AuditError("the audit log ends with a partial entry")
        lines = buf[:-1].split(b"\n")
        if pos > 0 and len(lines) < 2:
            raise AuditError("the last audit entry is too long")
        entry = _parse_line(lines[-1])
        if entry is None or not _hash_ok(entry):
            raise AuditError("the last audit entry is damaged")
        return entry

    def append(
        self,
        action: str,
        *,
        actor: str,
        role: str,
        outcome: AuditOutcome,
        target: str | None = None,
        details: Mapping[str, Any] | None = None,
        request_id: str | None = None,
        client_ip: str | None = None,
    ) -> AuditEntry:
        """Write one entry durably and return it. Raises AuditError on any failure.

        `details` must never hold secrets; as a second line of defence, values under secret-looking
        keys are redacted and strings capped. `request_id` defaults to the current request's ID.
        """
        if not ACTION_RE.match(action):
            raise AuditError("audit actions are dotted lower-case names")
        if outcome not in ("success", "failure", "denied"):
            raise AuditError("unknown audit outcome")
        safe_details = redact(dict(details or {}), max_string=500)
        with self._exclusive():
            last = self._last_entry()
            body: dict[str, Any] = {
                "seq": 0 if last is None else last.seq + 1,
                "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "actor": _bounded(actor, 128) or "unknown",
                "role": _bounded(role, 32) or "none",
                "action": action,
                "target": _bounded(target, 200),
                "outcome": outcome,
                "details": safe_details,
                "request_id": _bounded(request_id or get_request_id(), 64),
                "client_ip": _bounded(client_ip, 64),
                "prev_hash": GENESIS_HASH if last is None else last.hash,
            }
            body["hash"] = entry_hash(body["prev_hash"], body)
            entry = AuditEntry.model_validate(body)
            line = (canonical_json(body) + "\n").encode("utf-8")
            try:
                fd = os.open(self.path, _APPEND_FLAGS, 0o600)
                try:
                    written = os.write(fd, line)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError as exc:
                raise AuditError("the audit log cannot be written") from exc
            if written != len(line):
                raise AuditError("the audit entry was only partly written")
            return entry

    # -- reading ---------------------------------------------------------------------------------

    def _lines(self) -> Iterator[bytes]:
        try:
            with self.path.open("rb") as fh:
                yield from fh
        except FileNotFoundError:
            return
        except OSError as exc:
            raise AuditError("the audit log cannot be read") from exc

    def tail(self, limit: int) -> list[AuditEntry]:
        """The last `limit` entries, oldest first (like `tail`). Unparseable lines are skipped."""
        limit = max(1, min(int(limit), MAX_TAIL))
        lines: deque[bytes] = deque(maxlen=limit)
        for line in self._lines():
            if line.strip():
                lines.append(line)
        entries = [_parse_line(line.rstrip(b"\r\n")) for line in lines]
        return [e for e in entries if e is not None]

    def verify(self) -> tuple[bool, int | None]:
        """(True, None) when the whole chain is intact, else (False, seq of the first bad entry).

        The first bad entry is the first line that does not parse, is out of sequence, does not chain
        from the previous hash, or does not match its own hash. An empty or missing log is intact.
        """
        expected_seq = 0
        prev_hash = GENESIS_HASH
        for raw in self._lines():
            if not raw.endswith(b"\n"):
                return False, expected_seq
            entry = _parse_line(raw[:-1])
            if entry is None or entry.seq != expected_seq or entry.prev_hash != prev_hash or not _hash_ok(entry):
                return False, expected_seq
            prev_hash = entry.hash
            expected_seq += 1
        return True, None

    def count(self) -> int:
        return sum(1 for line in self._lines() if line.strip())
