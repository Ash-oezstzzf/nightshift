"""The local scan report: a scanner that did not work is an ERROR, never a pass."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts.security import scan
from scripts.security.scan import Result, Scan, ScanError

PARSERS: list[tuple[Callable[[str], list[str]], object, object, str]] = [
    (
        scan.parse_bandit,
        {"errors": [], "results": []},
        {
            "errors": [],
            "results": [
                {
                    "test_id": "B602",
                    "issue_severity": "HIGH",
                    "issue_text": "shell",
                    "filename": "src\\a.py",
                    "line_number": 3,
                }
            ],
        },
        "B602 high: shell (src/a.py:3)",
    ),
    (
        scan.parse_pip_audit,
        {"dependencies": [{"name": "a", "version": "1", "vulns": []}]},
        {"dependencies": [{"name": "a", "version": "1", "vulns": [{"id": "PYSEC-1", "fix_versions": ["2"]}]}]},
        "PYSEC-1: a 1 (fixed in: 2)",
    ),
    (
        scan.parse_npm_audit,
        {"vulnerabilities": {}},
        {"vulnerabilities": {"a": {"severity": "high", "name": "a", "range": "<2"}}},
        "high: a <2",
    ),
    (scan.parse_gitleaks, [], [{"RuleID": "key", "File": "a.py", "StartLine": 2, "Secret": "s"}], "key: a.py:2"),
    (
        scan.parse_osv,
        {"results": []},
        {
            "results": [
                {
                    "source": {"path": "lock"},
                    "packages": [{"package": {"name": "a", "version": "1"}, "vulnerabilities": [{"id": "GHSA-1"}]}],
                }
            ]
        },
        "GHSA-1: a 1 (lock)",
    ),
    (
        scan.parse_trivy,
        {"Results": None},
        {
            "Results": [
                {"Target": "Dockerfile", "Misconfigurations": [{"ID": "DS-1", "Severity": "HIGH", "Title": "root"}]}
            ]
        },
        "DS-1 high: root (Dockerfile)",
    ),
    (
        scan.parse_licences,
        {"missing": [], "problems": []},
        {"missing": [], "problems": [{"ecosystem": "npm", "name": "a", "version": "1", "reason": "not allowed: X"}]},
        "npm a 1: not allowed: X",
    ),
]


@pytest.mark.parametrize(("parse", "clean", "dirty", "finding"), PARSERS)
def test_parsers(parse: Callable[[str], list[str]], clean: object, dirty: object, finding: str) -> None:
    assert parse(json.dumps(clean)) == []
    assert parse(json.dumps(dirty)) == [finding]
    with pytest.raises(ScanError):
        parse("not json")


def test_partial_scans_are_errors() -> None:
    with pytest.raises(ScanError):
        scan.parse_bandit(json.dumps({"errors": [{"filename": "a"}], "results": []}))
    with pytest.raises(ScanError):
        scan.parse_pip_audit(json.dumps({"dependencies": [{"name": "a", "skip_reason": "not found"}]}))
    with pytest.raises(ScanError):
        scan.parse_npm_audit(json.dumps({"error": {"code": "ENOTFOUND"}}))
    with pytest.raises(ScanError):
        scan.parse_licences(json.dumps({"missing": ["a"], "problems": []}))


def _run(code: str, tool: str = "python", hide: dict[str, str] | None = None) -> Result:
    step = Scan("Test", tool, ["--version"], ["-c", code], scan.parse_gitleaks)
    return scan.run_scan(step, {"python": sys.executable}, hide or {})


LEAK = '[{"RuleID": "key", "File": "FOLDER/a.py", "StartLine": 2}]'


def test_run_scan_states(tmp_path: Path) -> None:
    clean = _run("print('[]')")
    assert (clean.status, clean.exit_code, clean.version) == ("PASS", 0, sys.version.split()[0])
    leak = LEAK.replace("FOLDER", tmp_path.as_posix())
    found = _run(f"print('''{leak}'''); raise SystemExit(1)", hide={str(tmp_path): "<copy>"})
    assert (found.status, found.findings) == ("FINDINGS", ["key: a.py:2"])
    assert _run("print('[]'); raise SystemExit(3)").status == "ERROR"
    crashed = _run("raise SystemExit('no network')")
    assert crashed.status == "ERROR" and "no network" in crashed.detail
    assert _run("", tool="missing").status == "ERROR"


def test_the_report_escapes_text_and_says_what_failed() -> None:
    results = [
        Result("One", "FINDINGS", "1.0", "one .", 1, 2.0, [f"a | b `{i}`" for i in range(scan.MAX_ROWS + 2)]),
        Result("Two", "ERROR", detail="two is not in .tools/"),
    ]
    text = scan.render(results, datetime(2026, 1, 2, 3, 4, tzinfo=UTC), "abc1234", 5)
    assert "2026-01-02 03:04 UTC" in text and "`abc1234`" in text
    assert "| Two | ? | ERROR | ? | none | 0 |" in text and "ERROR: two is not in .tools/" in text
    assert "- a \\| b '0'" in text and "- and 2 more" in text


def test_tools_come_from_the_tools_folder_first(tmp_path: Path) -> None:
    name = "gitleaks.exe" if sys.platform == "win32" else "gitleaks"
    for version in ("gitleaks-8.0.0", "gitleaks-8.1.0"):
        (tmp_path / version).mkdir()
        (tmp_path / version / name).touch(mode=0o755)
        (tmp_path / version / "gitleaks_checksums.txt").touch()
    assert Path(scan.find_tools(tmp_path)["gitleaks"]) == tmp_path / "gitleaks-8.1.0" / name


def test_the_plan_needs_only_known_tools(tmp_path: Path) -> None:
    offline = scan.plan(tmp_path, tmp_path, trivy_db=False)
    assert {s.tool for s in offline} == {"python", "npm", "gitleaks", "osv-scanner", "trivy"}
    assert "--skip-check-update" in next(s for s in offline if s.name == "Trivy").command
    online = scan.plan(tmp_path, tmp_path, trivy_db=True)
    assert "vuln,misconfig" in next(s for s in online if s.name == "Trivy").command


@pytest.mark.parametrize(("status", "expected"), [("PASS", 0), ("FINDINGS", 1), ("ERROR", 1)])
def test_exit_status_and_report(
    status: str, expected: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(scan, "copy_files", lambda which, folder: 3)
    monkeypatch.setattr(scan, "run_scan", lambda step, tools, hide: Result(step.name, status))
    out = tmp_path / "docs" / "report.md"
    assert scan.main(["--out", str(out)]) == expected
    assert "with 3 new or changed files" in out.read_text(encoding="utf-8")
    assert "Trivy" in capsys.readouterr().out
