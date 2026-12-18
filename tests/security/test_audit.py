"""The hash-chained audit log (C-10; T-10, T-13, T-14)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from nightshift.contracts import AuditEntry
from nightshift.security.audit import GENESIS_HASH, AuditError, AuditLog, entry_hash
from nightshift.security.logging import request_id_var


@pytest.fixture
def log(tmp_path: Path) -> AuditLog:
    return AuditLog(tmp_path / "nested" / "audit.jsonl")


def fill(log: AuditLog, n: int) -> list[AuditEntry]:
    return [
        log.append(f"test.event{i}", actor="vera", role="viewer", outcome="success", target=f"t{i}") for i in range(n)
    ]


def rewrite(log: AuditLog, lines: list[str]) -> None:
    log.path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def read_lines(log: AuditLog) -> list[str]:
    return log.path.read_text(encoding="utf-8").splitlines()


def test_c10_append_builds_a_chain(log: AuditLog) -> None:
    entries = fill(log, 3)
    assert [e.seq for e in entries] == [0, 1, 2]
    assert entries[0].prev_hash == GENESIS_HASH
    assert entries[1].prev_hash == entries[0].hash
    body = entries[2].model_dump(mode="json", exclude={"hash"})
    assert entries[2].hash == entry_hash(entries[1].hash, body)
    assert log.verify() == (True, None)
    assert log.count() == 3


def test_c10_entry_fields_and_request_id_default(log: AuditLog) -> None:
    token = request_id_var.set("req-abcdefgh")
    try:
        entry = log.append(
            "fix.approved",
            actor="alma",
            role="approver",
            outcome="success",
            target="inc-0123456789ab",
            details={"proposal_sha256": "ab" * 32},
            client_ip="192.0.2.1",
        )
    finally:
        request_id_var.reset(token)
    assert entry.request_id == "req-abcdefgh"
    assert entry.client_ip == "192.0.2.1"
    stored = AuditEntry.model_validate_json(read_lines(log)[0])
    assert stored == entry


def test_c10_details_never_hold_secrets(log: AuditLog) -> None:
    entry = log.append(
        "auth.test",
        actor="vera",
        role="viewer",
        outcome="failure",
        details={"password": "hunter2", "nested": {"csrf_token": "tok"}, "note": "n" * 2000},
    )
    assert entry.details["password"] == "[redacted]"
    assert entry.details["nested"] == {"csrf_token": "[redacted]"}
    assert len(entry.details["note"]) < 600
    assert "hunter2" not in log.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("action", ["", "Bad Action", "x" * 65, "a;b"])
def test_c10_action_names_are_checked(log: AuditLog, action: str) -> None:
    with pytest.raises(AuditError):
        log.append(action, actor="a", role="r", outcome="success")


def test_c10_unknown_outcome_refused(log: AuditLog) -> None:
    with pytest.raises(AuditError):
        log.append("a.b", actor="a", role="r", outcome="maybe")  # type: ignore[arg-type]


def test_c10_verify_detects_an_edit(log: AuditLog) -> None:
    fill(log, 5)
    lines = read_lines(log)
    data = json.loads(lines[2])
    data["actor"] = "mallory"
    lines[2] = json.dumps(data, sort_keys=True, separators=(",", ":"))
    rewrite(log, lines)
    assert log.verify() == (False, 2)


def test_c10_verify_detects_an_edit_with_recomputed_hash(log: AuditLog) -> None:
    """Re-hashing the edited entry still breaks the link to the next one."""
    fill(log, 5)
    lines = read_lines(log)
    data = json.loads(lines[2])
    data["outcome"] = "failure"
    body = {k: v for k, v in data.items() if k != "hash"}
    data["hash"] = entry_hash(data["prev_hash"], body)
    lines[2] = json.dumps(data, sort_keys=True, separators=(",", ":"))
    rewrite(log, lines)
    assert log.verify() == (False, 3)


def test_c10_verify_detects_a_deletion(log: AuditLog) -> None:
    fill(log, 5)
    lines = read_lines(log)
    del lines[1]
    rewrite(log, lines)
    assert log.verify() == (False, 1)


def test_c10_verify_detects_reordering(log: AuditLog) -> None:
    fill(log, 5)
    lines = read_lines(log)
    lines[1], lines[3] = lines[3], lines[1]
    rewrite(log, lines)
    assert log.verify() == (False, 1)


def test_c10_verify_detects_garbage_and_partial_lines(log: AuditLog) -> None:
    fill(log, 2)
    with log.path.open("a", encoding="utf-8") as fh:
        fh.write("not json\n")
    assert log.verify() == (False, 2)
    rewrite(log, read_lines(log)[:2])
    with log.path.open("ab") as fh:
        fh.write(b'{"seq": 2')
    assert log.verify() == (False, 2)


def test_c10_empty_or_missing_log_is_intact(log: AuditLog) -> None:
    assert log.verify() == (True, None)
    assert log.tail(5) == []
    log.path.parent.mkdir(parents=True)
    log.path.write_bytes(b"")
    assert log.verify() == (True, None)


def test_c10_append_refuses_to_chain_onto_damage(log: AuditLog) -> None:
    fill(log, 2)
    lines = read_lines(log)
    data = json.loads(lines[-1])
    data["actor"] = "mallory"
    lines[-1] = json.dumps(data)
    rewrite(log, lines)
    with pytest.raises(AuditError, match="damaged"):
        log.append("x.y", actor="a", role="r", outcome="success")
    with log.path.open("ab") as fh:
        fh.write(b'{"partial"')
    with pytest.raises(AuditError, match="partial"):
        log.append("x.y", actor="a", role="r", outcome="success")


def test_c10_append_fails_closed_when_unwritable(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    log = AuditLog(blocker / "audit.jsonl")  # parent is a file: cannot be created
    with pytest.raises(AuditError, match="cannot be written"):
        log.append("x.y", actor="a", role="r", outcome="success")


def test_c10_append_fails_when_log_unreadable(tmp_path: Path) -> None:
    log = AuditLog(tmp_path)  # a directory, not a file
    with pytest.raises(AuditError):
        log.append("x.y", actor="a", role="r", outcome="success")
    with pytest.raises(AuditError):
        log.verify()


def test_c10_long_last_line_is_refused(log: AuditLog) -> None:
    log.path.parent.mkdir(parents=True)
    log.path.write_bytes(b"x" * (300 * 1024) + b"\n")
    with pytest.raises(AuditError, match="too long"):
        log.append("x.y", actor="a", role="r", outcome="success")


def test_c10_chain_continues_across_instances(log: AuditLog) -> None:
    fill(log, 2)
    other = AuditLog(log.path)  # e.g. the CLI in another process
    entry = other.append("cli.event", actor="cli", role="admin", outcome="success")
    assert entry.seq == 2
    fill(log, 1)
    assert log.verify() == (True, None)


def test_c10_concurrent_appends_keep_one_chain(log: AuditLog) -> None:
    def worker(n: int) -> None:
        for i in range(10):
            log.append("thread.event", actor=f"t{n}", role="r", outcome="success", target=str(i))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert log.verify() == (True, None)
    assert log.count() == 50


def test_c10_tail_returns_newest_in_order(log: AuditLog) -> None:
    fill(log, 10)
    tail = log.tail(3)
    assert [e.seq for e in tail] == [7, 8, 9]
    assert [e.seq for e in log.tail(0)] == [9]  # clamped to at least one
    with log.path.open("a", encoding="utf-8") as fh:
        fh.write("garbage\n\n")
    assert [e.seq for e in log.tail(2)] == [9]
