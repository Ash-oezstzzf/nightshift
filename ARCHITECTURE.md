# Architecture

Nightshift is an on-call agent for a simulated online shop. An alert fires, a small local model
investigates with read-only tools, and it proposes one fix from a fixed list. A person approves or
rejects it. After a fix, code checks whether the shop recovered, and a postmortem is written.

It is a portfolio project. The shop, its people and its incidents are made up, and nobody uses it in
production. `SPEC.md` is the full contract; this page is the map.

## The parts

```mermaid
flowchart LR
    browser["Browser<br/>Angular app"]
    client["MCP client<br/>(optional)"]
    subgraph process["Nightshift: one Python process"]
        guard["Security middleware<br/>host, headers, limits"]
        routes["API routes<br/>session, role, CSRF"]
        manager["Incident manager"]
        agent["Investigator<br/>loop, budgets, checker"]
        mcp["MCP server<br/>9 read-only tools"]
        executor["Executor<br/>re-checks everything"]
        shop["Simulated shop<br/>in memory"]
    end
    model["Ollama<br/>local model"]
    files[("Users, MCP keys,<br/>audit log")]

    browser -- "HTTP, same origin" --> guard
    client -- "bearer key" --> guard
    guard --> routes
    guard -- "/mcp" --> mcp
    routes --> manager
    manager -- "start" --> agent
    agent -- "prompt" --> model
    agent -- "tool call" --> mcp
    mcp -- "read" --> shop
    manager -- "approved fix only" --> executor
    executor -- "change" --> shop
    routes -- "audit before acting" --> files
```

| Part | Where | What it does |
| --- | --- | --- |
| Shop | `src/nightshift/sim/` | 12 services and one outside payment provider: metrics, logs, traces, changes, alerts, 8 fault types. The same seed gives the same data |
| Tools | `src/nightshift/tools/`, `mcp_server.py` | 9 read-only tools, runbook and past-incident search, served over MCP |
| Agent | `src/nightshift/agent/` | The investigation loop, prompts, injection flags, the answer checker, the executor, the recovery check and the postmortem |
| API | `src/nightshift/api/` | Routes under `/api/v1`, incident life cycle, event stream, readiness, the built web app |
| Security | `src/nightshift/security/` | Users, sessions, keys, roles, CSRF, rate limits, headers, errors, logs, the audit log, the admin command |
| Web app | `web/` | Live mode against the API, and Replay mode from recorded JSON files without any backend |
| Evals | `scenarios/`, `evals/` | Scenarios with known answers, the scorer and two baselines without a model |

## One incident, step by step

1. An operator starts an investigation for an alert. Only one runs at a time.
2. The agent loop fetches the alerts and recent changes, then lets the model choose tools. Code checks
   every tool name and argument. Tool calls, model calls, tokens and time are limited.
3. The model writes a diagnosis in a fixed JSON shape. Code checks it: every cited evidence ID must
   have been returned in this investigation, and the fix must be on the list. One corrective retry; after
   that the answer is marked invalid and no fix is offered.
4. The browser sees each step as it happens, then the proposal and any injection flags.
5. An approver approves. The request carries the SHA-256 of the proposal they saw. The server writes the
   audit entry first; if that fails, nothing runs.
6. The executor checks the role, the hash, the action and its parameters again, then changes the shop.
7. Time moves on by 10 simulated minutes. Code compares the metrics with the healthy baseline and says
   recovered or not. The postmortem's timeline comes from recorded facts; the model writes the prose.

## Trust boundaries

The names match the [threat model](docs/security/threat-model.md), which lists the threats and controls.

| Boundary | Not trusted | What stands there |
| --- | --- | --- |
| TB1, clients to the API | Every request | Host allow-list, size and time limits, session, role, CSRF token, strict validation, rate limits |
| TB2, API to the model | Everything the model writes | A JSON schema, the checker, text-only display. The address comes from configuration only |
| TB3, tool results to the model | Logs, traces, change notes, runbooks | Escaped and wrapped as data, scanned and flagged. The model has nothing that can change the shop |
| TB4, MCP clients | Holders of a key | Keys stored as hashes, limits per key, read-only tools |
| TB5, process to files | Other accounts on the machine | Files outside the code, for the service account only; a hash-chained audit log |
| TB6, build | Packages, actions, base images | Lockfiles with hashes, pinned digests and commit SHAs, scans, SBOMs, a licence check |

## Main decisions

**The model can only read.** The tools it can call have no write path, and the executor is reachable only
from the approve route. Prompt injection can therefore spoil a diagnosis, but it cannot run a fix. Detecting
injected text is a warning for the person, not the control.

**Approval is bound to the exact proposal.** A hash of the fix travels with the decision, so a proposal
that changed after someone read it cannot run by mistake.

**Code decides, the model suggests.** Budgets, evidence checks, the list of fixes, the recovery check and
the postmortem timeline are ordinary code. This is what makes a small local model usable at all.

**MCP inside the process.** The agent uses the same MCP server that outside clients see, through an
in-process client. One set of tool definitions serves both, and tests compare the two paths.

**One process, state in memory.** The shop, sessions, rate limits and incidents live in memory. That keeps
the system small and is enough for one team. The cost: a restart signs everyone out and forgets open
incidents, and there can be only one replica. Users, keys and the audit log are files and survive.

**A hash-chained file as the audit log.** Each entry includes the hash of the one before, so an edit or a
deletion in the middle shows. No database is needed. Someone who can rewrite the whole file can also
rebuild the chain, or cut entries off its end, so copies belong on another machine.

**The API serves the web app.** One origin means no CORS, `SameSite=Strict` cookies and a strict content
security policy.

**The container keeps the repository layout.** The code finds runbooks, scenarios and the web build from
its own location. The image therefore copies `src/` to `/app/src` instead of installing a package into
`site-packages`, where those folders would not be found. Application files belong to root, the process runs
as user 10001, and only `/var/lib/nightshift` is writable.

**The model server has no way out.** In `compose.yaml` Ollama sits on an internal network without
published ports, because it has no authentication. A separate one-time container downloads the model.

**Extras only where they measurably help.** Search by meaning (Qdrant, an embedding model and a reranker), a
LangGraph version of the loop, and a fine-tuned alert classifier were built and measured. None was clearly better
than the simple version, so keyword search and the plain loop ship, and the container image has none of these
packages. `NIGHTSHIFT_RUNBOOK_SEARCH` and `NIGHTSHIFT_AGENT` switch the first two on; the classifier is only an
experiment in `evals/triage/`. The numbers are in [evals/results](evals/results/README.md).

## Left out on purpose

- **Real integrations.** No cloud, ticket or chat systems. A real shop would need a write path with its
  own credentials, limits and rollback.
- **Fixes without a person.** There is no automatic mode and no timer that approves.
- **TLS, single sign-on and a second factor.** A reverse proxy provides TLS and can add the others
  (accepted risks R-09 and R-11).
- **A database, several replicas and high availability.** See "One process" above.
- **A metrics endpoint.** Health, readiness, JSON logs and the audit log are what there is to monitor.
- **Memory between investigations.** Each one starts fresh, so one poisoned incident cannot affect the next.
- **Paid or remote models.** Everything runs on one machine with free, open-source parts.

## What has not been proved

The Dockerfile and `compose.yaml` were written on a machine without Docker. The same file layout, with a
separate virtual environment, was started and tested there. The container job in
`.github/workflows/security.yml` builds the image, scans it, starts it without a model, checks that it runs
without root, and stops it. It only validates `compose.yaml`: starting Nightshift together with the Ollama
container has never been tried.
