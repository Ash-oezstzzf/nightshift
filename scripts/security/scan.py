"""Run every scanner that works on this machine and write docs/security/scan-results.md.

    scripts/security/scan.ps1            (Windows)      scripts/security/scan.sh            (Linux, macOS)

The two scripts only find the Python environment; everything else is here, so both do the same. Scanner
binaries come from .tools/ or the PATH and are never downloaded. The report holds what each tool
said: a scanner that is missing, crashes or gives unreadable output is an ERROR, never a pass, and the
exit status is 1 unless every scan ran and found nothing.

Network: pip-audit, npm audit and OSV-Scanner send the names and versions of the public packages in the
lockfiles to PyPI, the npm registry and osv.dev. Trivy's vulnerability scan needs a database download, so
it runs only with --trivy-db; without it Trivy checks the configuration files with its built-in rules.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404 - runs a fixed list of scanners
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "security" / "scan-results.md"
LOCKS = ["requirements/runtime.txt", "requirements/dev.txt"]
TIMEOUT_S = 900
MAX_ROWS = 50

Findings = list[str]


class ScanError(Exception):
    """The scanner did not give a result: missing, crashed, timed out or unreadable."""


@dataclass(frozen=True)
class Scan:
    name: str
    tool: str  # key in the resolved tools
    version: Sequence[str]  # arguments that print the version
    command: Sequence[str]  # arguments of the scan
    parse: Callable[[str], Findings]
    folder: str = "."  # where it runs, relative to the repository
    env: Mapping[str, str] = field(default_factory=dict)
    note: str = ""


@dataclass
class Result:
    name: str
    status: str  # PASS, FINDINGS or ERROR
    version: str = "?"
    command: str = ""
    exit_code: int | None = None
    seconds: float = 0.0
    findings: Findings = field(default_factory=list)
    detail: str = ""
    note: str = ""


# -- what each tool said ------------------------------------------------------------------------------


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ScanError("the output is not JSON") from exc


def _dict(text: str) -> dict[str, Any]:
    data = _json(text)
    if not isinstance(data, dict):
        raise ScanError("the output does not have the expected shape")
    return data


def _place(raw: str) -> str:
    """A path relative to the repository, with forward slashes (no home folder in the report)."""
    text = raw.replace("\\", "/")
    root = ROOT.as_posix()
    return text[len(root) + 1 :] if text.lower().startswith(root.lower() + "/") else text


def parse_bandit(text: str) -> Findings:
    data = _dict(text)
    if data.get("errors"):
        raise ScanError(f"{len(data['errors'])} files could not be read")
    return [
        f"{r['test_id']} {r['issue_severity'].lower()}: {r['issue_text']} ({_place(r['filename'])}:{r['line_number']})"
        for r in data["results"]
    ]


def parse_pip_audit(text: str) -> Findings:
    dependencies = _dict(text)["dependencies"]
    skipped = [d["name"] for d in dependencies if "skip_reason" in d]
    if skipped:
        raise ScanError(f"packages were skipped: {', '.join(skipped)}")
    found: list[str] = []
    for dep in dependencies:
        for vuln in dep["vulns"]:
            fixed = ", ".join(vuln["fix_versions"]) or "no fix"
            found.append(f"{vuln['id']}: {dep['name']} {dep['version']} (fixed in: {fixed})")
    return sorted(set(found))


def parse_npm_audit(text: str) -> Findings:
    data = _dict(text)
    if "error" in data or "vulnerabilities" not in data:
        raise ScanError("npm audit gave no result")
    return [f"{v['severity']}: {v['name']} {v['range']}" for v in data["vulnerabilities"].values()]


def parse_gitleaks(text: str) -> Findings:
    leaks = _json(text)
    if not isinstance(leaks, list):
        raise ScanError("the output does not have the expected shape")
    # Never the match itself: a report must not repeat a secret.
    return [f"{x['RuleID']}: {_place(x['File'])}:{x['StartLine']} {x.get('Commit', '')[:12]}".strip() for x in leaks]


def parse_osv(text: str) -> Findings:
    found: list[str] = []
    for result in _dict(text).get("results") or []:
        source = _place(result["source"]["path"])
        for entry in result["packages"]:
            package = entry["package"]
            for vuln in entry.get("vulnerabilities") or []:
                found.append(f"{vuln['id']}: {package['name']} {package['version']} ({source})")
    return sorted(set(found))


def parse_trivy(text: str) -> Findings:
    found: list[str] = []
    for result in _dict(text).get("Results") or []:
        target = _place(result["Target"])
        for m in result.get("Misconfigurations") or []:
            found.append(f"{m['ID']} {m['Severity'].lower()}: {m['Title']} ({target})")
        for v in result.get("Vulnerabilities") or []:
            found.append(
                f"{v['VulnerabilityID']} {v['Severity'].lower()}: {v['PkgName']} {v['InstalledVersion']} ({target})"
            )
    return found


def parse_licences(text: str) -> Findings:
    data = _dict(text)
    if data["missing"]:
        raise ScanError(f"not installed, so not checked: {', '.join(data['missing'])}")
    return [f"{p['ecosystem']} {p['name']} {p['version']}: {p['reason']}" for p in data["problems"]]


# -- running them -------------------------------------------------------------------------------------


def find_tools(tools_dir: Path) -> dict[str, str]:
    """Where each tool is. Pinned copies in .tools/ win over the PATH."""
    found = {"python": sys.executable}
    for name in ("gitleaks", "osv-scanner", "trivy"):
        copies = sorted(p for p in tools_dir.glob(f"{name}-*/{name}*") if p.is_file() and _is_program(p))
        path = str(copies[-1]) if copies else shutil.which(name)
        if path:
            found[name] = path
    npm = shutil.which("npm")
    if npm:
        found["npm"] = npm
    return found


def _is_program(path: Path) -> bool:
    return path.suffix == ".exe" if os.name == "nt" else path.suffix == "" and os.access(path, os.X_OK)


UNCOMMITTED = ("--modified", "--others")
EVERYTHING = ("--cached", "--others")


def copy_files(which: Sequence[str], folder: Path) -> int:
    """Copy the files git knows or would add (never ignored ones) to `folder`; returns how many.

    Uncommitted files get their own secret scan, because the history scan cannot see them. Trivy gets a
    copy of everything, because it first hashes a whole working tree and that takes minutes here.
    """
    git = shutil.which("git")
    if git is None:
        raise ScanError("git is not installed")
    listed = subprocess.run(  # noqa: S603  # nosec B603 - fixed, read-only git command
        [git, "ls-files", "-z", *which, "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        timeout=TIMEOUT_S,
        check=True,
    )
    count = 0
    for name in set(filter(None, listed.stdout.decode("utf-8").split("\0"))):
        source = ROOT / name
        if source.is_file() and not source.is_symlink():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            count += 1
    return count


def plan(uncommitted: Path, everything: Path, *, trivy_db: bool) -> list[Scan]:
    py_locks = [arg for lock in LOCKS for arg in ("-r", lock)]
    trivy = ["fs", "--severity", "MEDIUM,HIGH,CRITICAL", "--format", "json", "--quiet"]
    if trivy_db:
        trivy_what, trivy_note = ["--scanners", "vuln,misconfig"], ""
    else:
        trivy_what = ["--scanners", "misconfig", "--skip-check-update"]
        trivy_note = "Configuration files only, with built-in rules: the package scan needs `--trivy-db` (a download)."
    leaks = ["--no-banner", "--redact", "--report-format", "json", "--report-path", "-"]
    return [
        Scan(
            "Bandit",
            "python",
            ["-m", "bandit", "--version"],
            ["-m", "bandit", "-q", "-c", "pyproject.toml", "-f", "json", "-r", "src", "evals", "scripts"],
            parse_bandit,
        ),
        Scan(
            "pip-audit",
            "python",
            ["-m", "pip_audit", "--version"],
            [
                "-m",
                "pip_audit",
                "--require-hashes",
                "--disable-pip",
                "--progress-spinner",
                "off",
                "-f",
                "json",
                *py_locks,
            ],
            parse_pip_audit,
        ),
        Scan("npm audit", "npm", ["--version"], ["audit", "--package-lock-only", "--json"], parse_npm_audit, "web"),
        Scan("gitleaks, history", "gitleaks", ["version"], ["git", ".", *leaks], parse_gitleaks),
        Scan(
            "gitleaks, uncommitted files",
            "gitleaks",
            ["version"],
            ["dir", str(uncommitted), *leaks],
            parse_gitleaks,
        ),
        Scan(
            "OSV-Scanner",
            "osv-scanner",
            ["--version"],
            ["scan", "source", "--format", "json", "--verbosity", "error", "--recursive", "."],
            parse_osv,
        ),
        Scan(
            "Trivy",
            "trivy",
            ["--version"],
            [*trivy, *trivy_what, str(everything)],
            parse_trivy,
            env={"TRIVY_DISABLE_TELEMETRY": "true", "TRIVY_SKIP_VERSION_CHECK": "true"},
            note=trivy_note,
        ),
        Scan(
            "Licences",
            "python",
            ["--version"],
            ["scripts/security/licences.py", "--json"],
            parse_licences,
            note="Our own check; the version is Python's.",
        ),
    ]


def _run(program: str, args: Sequence[str], folder: Path, env: Mapping[str, str]) -> tuple[int, str, str]:
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 - programs and arguments come from plan(), no shell
            [program, *args],
            cwd=folder,
            env={**os.environ, "PYTHONUTF8": "1", **env},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScanError(f"could not be run: {type(exc).__name__}") from exc
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def _shorten(finding: str, hide: Mapping[str, str]) -> str:
    """Paths inside a temporary copy become paths in the repository."""
    for folder in hide:
        finding = finding.replace(Path(folder).as_posix() + "/", "")
    return finding


def run_scan(scan: Scan, tools: Mapping[str, str], hide: Mapping[str, str]) -> Result:
    shown = " ".join([scan.tool, *scan.command])
    for text, instead in hide.items():
        shown = shown.replace(text, instead)
    result = Result(scan.name, "ERROR", command=shown, note=scan.note)
    program = tools.get(scan.tool)
    if program is None:
        result.detail = f"{scan.tool} is not in .tools/ or on the PATH"
        return result
    started = time.monotonic()
    try:
        _, out, err = _run(program, scan.version, ROOT, scan.env)
        number = re.search(r"\d+(?:\.\d+)+", out or err)
        result.version = number[0] if number else "?"
        result.exit_code, out, err = _run(program, scan.command, ROOT / scan.folder, scan.env)
        try:
            result.findings = [_shorten(finding, hide) for finding in scan.parse(out)]
        except (ScanError, KeyError, TypeError, AttributeError) as exc:
            tail = (err.strip().splitlines() or ["no message"])[-1][:300]
            raise ScanError(f"exit status {result.exit_code}, {exc}; last message: {_place(tail)}") from exc
        if result.exit_code != 0 and not result.findings:
            raise ScanError(f"exit status {result.exit_code} without a finding")
        result.status = "FINDINGS" if result.findings else "PASS"
    except ScanError as exc:
        result.detail = str(exc)
    result.seconds = time.monotonic() - started
    return result


# -- the report ---------------------------------------------------------------------------------------


def _cell(text: str) -> str:
    return " ".join(text.replace("|", "\\|").replace("`", "'").split())


def render(results: Sequence[Result], when: datetime, commit: str, uncommitted: int) -> str:
    lines = [
        "# Security scan results",
        "",
        "Written by `scripts/security/scan.py` (run it with `scan.ps1` or `scan.sh`). Do not edit it by hand:",
        "assessments belong in the change that fixes a finding, or in the threat model's accepted risks.",
        "",
        f"Run on {when.astimezone(UTC):%Y-%m-%d %H:%M} UTC, on {sys.platform}, at commit `{commit}` with "
        f"{uncommitted} new or changed files that were not committed yet.",
        "",
        "| Scan | Version | Result | Findings | Exit status | Seconds |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        count = "?" if r.status == "ERROR" else str(len(r.findings))
        code = "none" if r.exit_code is None else str(r.exit_code)
        lines.append(f"| {r.name} | {r.version} | {r.status} | {count} | {code} | {r.seconds:.0f} |")
    lines += [
        "",
        "PASS: the scan ran and found nothing. FINDINGS: listed below. ERROR: no result, so nothing is known.",
        "Not part of this run: container images (Docker, in `security.yml`) and OWASP ZAP",
        "([zap-results.md](zap-results.md)).",
    ]
    for r in results:
        lines += ["", f"## {r.name}", "", "```text", r.command, "```", ""]
        if r.note:
            lines += [r.note, ""]
        if r.status == "ERROR":
            lines.append(f"ERROR: {_cell(r.detail)}")
        elif not r.findings:
            lines.append("Nothing found.")
        else:
            lines += [f"- {_cell(f)}" for f in r.findings[:MAX_ROWS]]
            if len(r.findings) > MAX_ROWS:
                lines.append(f"- and {len(r.findings) - MAX_ROWS} more")
    return "\n".join(lines) + "\n"


def _commit() -> str:
    git = shutil.which("git")
    if git is None:
        return "unknown"
    code, out, _ = _run(git, ["rev-parse", "--short", "HEAD"], ROOT, {})
    return out.strip() if code == 0 else "unknown"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the local security scanners and write the report.")
    parser.add_argument("--tools-dir", type=Path, default=ROOT / ".tools", help="folder with the pinned scanners")
    parser.add_argument("--out", type=Path, default=REPORT, help="the report")
    parser.add_argument("--trivy-db", action="store_true", help="let Trivy download its vulnerability database")
    args = parser.parse_args(argv)
    tools = find_tools(args.tools_dir)
    results: list[Result] = []
    with tempfile.TemporaryDirectory(prefix="nightshift-scan-") as tmp:
        new, everything = Path(tmp) / "uncommitted", Path(tmp) / "everything"
        for folder in (new, everything):
            folder.mkdir()
        uncommitted = copy_files(UNCOMMITTED, new)
        copy_files(EVERYTHING, everything)
        hide = {str(new): "<copy of the uncommitted files>", str(everything): "<copy without ignored files>"}
        for scan in plan(new, everything, trivy_db=args.trivy_db):
            result = run_scan(scan, tools, hide)
            print(f"{result.status:9}{scan.name}: {result.detail or f'{len(result.findings)} findings'}", flush=True)
            results.append(result)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(results, datetime.now(UTC), _commit(), uncommitted), encoding="utf-8", newline="\n")
    print(f"wrote {args.out}")
    return 0 if all(r.status == "PASS" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
