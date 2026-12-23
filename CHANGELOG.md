# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - Unreleased

The first version. Nothing has been released yet.

### Added

- A simulated online shop with metrics, logs, traces, changes and alerts, 8 fault types, and data that is the
  same for the same seed.
- Nine read-only tools over MCP, including runbook and past-incident search.
- An investigating agent for a local model through Ollama, with limits on tool calls, steps, tokens and time,
  evidence checked in code, and flags for text that looks like prompt injection.
- Fixes from a fixed list that run only after an approver accepts the exact proposal, followed by a
  recovery check and a postmortem.
- Optional search by meaning over runbooks and past incidents: a Qdrant index in memory, an open embedding
  model and an open reranker, compared with keyword search on labelled queries.
- An optional LangGraph version of the investigation that reads the logs of the blamed service before it reports.
- An experiment: a small model fine-tuned with LoRA to sort alerts by type and severity, compared with word
  counts and with the same model without fine-tuning.
- Measured results for all 55 scenarios, score floors for the eval, and replays recorded with the real model.
- An API with an event stream, and an Angular web app with Live and Replay modes.
- 55 scenarios with a held-out split, a scorer and two baselines without a model.
- A Dockerfile, `compose.yaml` with a local model server, and `.env.example`.
- An operations runbook, an architecture description and a threat model.
- CI for tests, types, linting and end-to-end checks, and a security workflow: static analysis, secret,
  dependency, licence and configuration scans, SBOMs, a container scan and an OWASP ZAP baseline.
- `scripts/security/scan.ps1` and `scan.sh` for the same scans on one machine, and `zap.ps1` for ZAP.

### Security

- Users with roles, server-side sessions, CSRF protection, rate limits, strict input checks and security
  headers. Production settings are the default, and unsafe ones stop the start.
- Temporary passwords that must be replaced at the first sign-in.
- A hash-chained audit log that is written before anything changes.
- Pages are isolated from other origins (COOP, COEP, CORP), and errors are never cached.
