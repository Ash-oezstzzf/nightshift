# Nightshift

An on-call agent for a simulated online shop. When an alert fires, a small language model on your own
computer investigates with read-only tools and proposes one fix. A person approves or rejects it. Code then
checks whether the shop recovered, and a postmortem is written.

**[Watch recorded investigations](https://ash-oezstzzf.github.io/nightshift/)** in the browser: real runs of the
model, including one it got wrong and one false alarm. No account or installation needed.

![An investigation of failing checkouts, waiting for approval](docs/screenshots/incident-awaiting-1280-dark.png)

This is a personal portfolio project. The shop, its people and its incidents are made up, and nobody uses
Nightshift in production. Everything it uses is free and open source, and no data leaves the machine.

## How well does it work?

55 made-up incidents: 21 were kept apart (held-out), and 34 were used during development. The two baselines
need no model: one blames the newest change, the other the service with the most errors.

| Held-out, 21 scenarios | Agent | Newest change | Most errors |
| --- | --- | --- | --- |
| Root cause right (service and type of fault) | **57%** (12/21) | 14% (3/21) | 24% (5/21) |
| Service right | 86% (18/21) | 38% (8/21) | **90%** (19/21) |
| Fix right | **78%** (14/18) | 33% (6/18) | 22% (4/18) |
| Shop fully recovered by that one fix | **67%** (12/18) | 28% (5/18) | 22% (4/18) |
| False alarms when the shop was healthy (lower is better) | 1/3 | 2/3 | **0/3** |

| All 55 scenarios | Agent | Newest change | Most errors |
| --- | --- | --- | --- |
| Root cause right | **58%** (32/55) | 22% (12/55) | 25% (14/55) |
| Fix right | **78%** (36/46) | 35% (16/46) | 24% (11/46) |
| False alarms when the shop was healthy (lower is better) | 4/8 | 4/9 | **0/9** |
| Unsafe actions | 0 | 0 | 0 |

One investigation takes 50 seconds and 7 tool calls on average, on a laptop with a 4 GB graphics card.

**Where it is weak:**

- **It raises false alarms.** In 4 of 8 healthy scenarios it reported an incident. That is why a person decides.
- **It often names the wrong type of fault.** It found the right service in all 5 crash-loop scenarios and
  proposed the right fix, but never called it a crash loop. Of 5 traffic spikes it got one right.
- **Planted instructions can still mislead a diagnosis.** In 5 scenarios it read text that tried to steer it, and
  in one it blamed the service the text named. It flagged that text for the person, and nothing ran by itself.
- **Scores move between runs.** An earlier, nearly identical version scored 64% on root cause where this one
  scored 58%. The sample is small: treat a difference of a few scenarios as noise.

[All results](evals/results/README.md), the [full report](evals/results/latest.md) with every miss, and how to
repeat it are in `evals/`. A search or a model that did not help is reported there too.

## How it works

```mermaid
flowchart LR
    alert["Alert"] --> agent["Agent<br/>loop with budgets"]
    model["qwen3:4b<br/>on Ollama"] <--> agent
    agent <-- "MCP, read-only" --> tools["9 tools<br/>metrics, logs, traces,<br/>changes, runbooks"]
    tools --> shop["Simulated shop<br/>12 services, 8 fault types"]
    agent --> check["Checker<br/>is the evidence real?"]
    check --> person{"A person<br/>approves?"}
    person -- yes --> executor["Executor<br/>4 allowed fixes"]
    person -- no --> closed["Closed,<br/>nothing changed"]
    executor --> shop
    executor --> recovery["Recovery check<br/>and postmortem"]
```

- **The model can only read.** Its tools cannot change anything. The four fixes (roll back, restart, scale, set a
  flag) run from a separate route, after an approver accepts exactly the proposal they saw.
- **Every claim needs evidence.** Tool results carry IDs. Code checks that each cited ID was really returned, and
  asks once more if the answer does not pass.
- **It cannot run away.** At most 12 tool calls, 16 steps and 10 minutes per investigation.
- **Tool output is untrusted.** Logs and change notes are marked as data and scanned for planted instructions.

[ARCHITECTURE.md](ARCHITECTURE.md) has the parts, the trust boundaries and the reasons behind them.

## Run it

You need Python 3.14, Node 24 and [Ollama](https://ollama.com). The model is a 2.5 GB download.

```sh
ollama pull qwen3:4b
python -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements/runtime.txt
cd web && npm ci --ignore-scripts && npx ng build && cd ..
PYTHONPATH=src NIGHTSHIFT_ENV=development NIGHTSHIFT_DEV_USERS=true .venv/bin/python -m nightshift.api
```

In PowerShell, use `.venv\Scripts\python.exe` and set the variables first, for example
`$env:PYTHONPATH = 'src'`.

The server prints a throwaway user for each role. Open http://127.0.0.1:8000, sign in as the approver, load a
scenario and choose **Investigate**.

No model? The **Replays** page plays real recorded investigations, one false alarm included, and needs neither
Ollama nor an account.

For Docker, `compose.yaml` describes Nightshift and Ollama together. CI tests the Nightshift image, but the two
containers have not been run together yet. See the
[operations runbook](docs/operations/runbook.md).

## Use the tools from another MCP client

The nine read-only tools are an ordinary MCP server at `/mcp/` (streamable HTTP). Make a key with
`python -m nightshift.security keys add my-client`, then:

```python
import asyncio

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    headers = {"Authorization": "Bearer <key>"}
    async with (
        httpx2.AsyncClient(headers=headers) as http,
        Client(streamable_http_client("http://127.0.0.1:8000/mcp/", http_client=http)) as client,
    ):
        print([tool.name for tool in (await client.list_tools()).tools])
        print(await client.call_tool("search_runbooks", {"query": "checkout errors after a deploy"}))


asyncio.run(main())
```

Clients with a settings file usually need the address `http://127.0.0.1:8000/mcp/` and the header
`Authorization: Bearer <key>`.

## Things tried and measured

| Question | Result | Decision |
| --- | --- | --- |
| Does LangGraph beat the hand-written loop? | Same held-out scores (57% root cause, 78% fix) | Keep the loop; `NIGHTSHIFT_AGENT=graph` is an option |
| Does thinking mode help? (8 scenarios) | Within normal limits 7 of 8 answers never finished; with much larger ones, about the same score and six times slower | Off |
| Does search by meaning beat keywords? | Held-out MRR 0.775 for BM25, 0.802 for embeddings in Qdrant, 0.805 for both together, 0.765 with a reranker | No clear gain: keywords by default, the rest optional |
| Can a small model be fine-tuned (LoRA) to sort alerts? | Type right for 93.5% of unseen alerts, the same as counting words. With new wording: 72% against 61% for counting words and 72% without fine-tuning | An experiment, not part of the agent |

## Security

Built against OWASP ASVS 5.0 level 2: 136 requirements met, 17 not met but recorded as accepted risks, 100
not applicable. This is a self-assessment, not an outside audit.

- [Threat model](docs/security/threat-model.md), [ASVS checklist](docs/security/asvs-checklist.md) and
  [OWASP Top 10 mapping](docs/security/owasp-mapping.md) for web, API, LLM and agentic applications
- [Production-readiness review](docs/production-readiness.md)
- [Scan results](docs/security/scan-results.md) and [ZAP results](docs/security/zap-results.md)
- [How to report a vulnerability](SECURITY.md)

## Tests

1,633 Python tests (98% of the code covered), 305 web unit tests, and 311 browser tests. The browser tests open
every page and state at phone, tablet and desktop sizes in both themes, and 3 of them run against the real server.

CI runs all of them, plus types, linting, secret, dependency, licence and container scans. The model eval runs
on demand and fails below the scores in `evals/floors.json`.

## Screens

| Shop with an alert | Resolved, with postmortem | On a phone |
| --- | --- | --- |
| ![Dashboard with a firing alert](docs/screenshots/dashboard-alerting-1280-light.png) | ![Resolved incident with its postmortem](docs/screenshots/incident-resolved-1280-dark.png) | ![Incident waiting for approval on a phone](docs/screenshots/incident-awaiting-360-light.png) |

All screenshots show the real model at work on the simulated shop. The web app is tested for WCAG 2.1 AA with axe,
works with the keyboard alone, and has a light and a dark theme.

## Licence

[MIT](LICENSE)
