# Security scan results

Written by `scripts/security/scan.py` (run it with `scan.ps1` or `scan.sh`). Do not edit it by hand:
assessments belong in the change that fixes a finding, or in the threat model's accepted risks.

Run on 2026-12-22 20:48 UTC, on win32, at commit `0471b7b` with 127 new or changed files that were not committed yet.

| Scan | Version | Result | Findings | Exit status | Seconds |
| --- | --- | --- | --- | --- | --- |
| Bandit | 1.9.4 | FINDINGS | 1 | 1 | 18 |
| pip-audit | 2.10.1 | PASS | 0 | 0 | 31 |
| npm audit | 11.20.0 | PASS | 0 | 0 | 3 |
| gitleaks, history | 8.30.1 | PASS | 0 | 0 | 1 |
| gitleaks, uncommitted files | 8.30.1 | PASS | 0 | 0 | 1 |
| OSV-Scanner | 2.8.0 | PASS | 0 | 0 | 2 |
| Trivy | 0.77.0 | PASS | 0 | 0 | 2 |
| Licences | 3.14.7 | PASS | 0 | 0 | 0 |

PASS: the scan ran and found nothing. FINDINGS: listed below. ERROR: no result, so nothing is known.
Not part of this run: container images (Docker, in `security.yml`) and OWASP ZAP
([zap-results.md](zap-results.md)).

## Bandit

```text
python -m bandit -q -c pyproject.toml -f json -r src evals scripts
```

- B105 low: Possible hardcoded password: 'Choose your own password first.' (src/nightshift/security/errors.py:37)

## pip-audit

```text
python -m pip_audit --require-hashes --disable-pip --progress-spinner off -f json -r requirements/runtime.txt -r requirements/dev.txt
```

Nothing found.

## npm audit

```text
npm audit --package-lock-only --json
```

Nothing found.

## gitleaks, history

```text
gitleaks git . --no-banner --redact --report-format json --report-path -
```

Nothing found.

## gitleaks, uncommitted files

```text
gitleaks dir <copy of the uncommitted files> --no-banner --redact --report-format json --report-path -
```

Nothing found.

## OSV-Scanner

```text
osv-scanner scan source --format json --verbosity error --recursive .
```

Nothing found.

## Trivy

```text
trivy fs --severity MEDIUM,HIGH,CRITICAL --format json --quiet --scanners misconfig --skip-check-update <copy without ignored files>
```

Configuration files only, with built-in rules: the package scan needs `--trivy-db` (a download).

Nothing found.

## Licences

```text
python scripts/security/licences.py --json
```

Our own check; the version is Python's.

Nothing found.
