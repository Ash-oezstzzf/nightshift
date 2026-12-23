# Nightshift threat model

Version 1, written 17 December 2026 before the backend was built, and kept up to date with the code.
Method: STRIDE for the web application and its trust boundaries, plus the LLM and agent threats from
the OWASP Top 10 for LLM Applications (2025) and the OWASP Top 10 for Agentic Applications (2026).
Each threat has an ID (T-xx), the controls that answer it (C-xx, catalogued in section 8) and where
those controls are tested. The ASVS 5.0 Level 2 checklist (`asvs-checklist.md`) and the OWASP
mappings (`owasp-mapping.md`) refer to these IDs.

## 1. What is being protected

Nightshift is an on-call agent for a simulated shop. A small local model investigates alerts with
read-only tools, proposes one fix from an allow-list, and a person approves or rejects it. The shop is
simulated, but the system is built as if the fixes acted on real production services: a wrong or
forged fix is the worst outcome.

| ID | Asset | Why it matters |
| --- | --- | --- |
| A1 | Integrity of shop changes (fault injection, fixes) | A fix nobody approved, or a different fix from the one approved, is the main harm |
| A2 | Approval authority | Approving is the one privileged decision; it must be attributable to a person |
| A3 | Credentials: password hashes, session IDs, CSRF tokens, MCP keys | Lead to A1 and A2 |
| A4 | Audit log | Evidence of who did what; must be complete and tamper-evident |
| A5 | Availability of the API and the model (one local GPU) | An investigation takes minutes; the GPU is easy to exhaust |
| A6 | Internals: configuration, stack traces, file paths, the system prompt | Help an attacker; the system prompt is public by design (section 7) |
| A7 | The people using the UI (their browser session) | Cross-site scripting or clickjacking would act as them |
| A8 | Honesty of evaluation results | Published numbers must be what was measured |

## 2. Actors

| Actor | Capability | Trust |
| --- | --- | --- |
| Anonymous network client | Reaches the HTTP port | None |
| Viewer | Signed in; reads state, incidents and postmortems | Low |
| Operator | Viewer, plus changes the shop (reset, inject faults, advance time) and starts investigations | Medium |
| Approver | Operator, plus approves or rejects fixes and reads the audit log | High |
| MCP client | Holds an MCP key; calls the 9 read-only tools | Low (read only) |
| Telemetry author | Anyone whose text reaches logs, traces, change descriptions, runbooks or past incidents: in a real shop, customers (search terms, form fields), other teams (deploy notes), third parties (error messages from the payment provider) | None: this is the indirect prompt injection path |
| The model | Chooses tool calls and writes the diagnosis and postmortem text | None: its output is untrusted and checked |
| Malicious dependency or CI action | Code that runs at build or run time | None |
| Host administrator | Shell on the machine or container host | Full (out of scope, section 9) |

## 3. Architecture and trust boundaries

```text
                 TB1 (HTTP, untrusted clients)
 Browser ───────────────┐                         TB4 (MCP, key holders)
 (Angular app,          │      ┌──────────────────────────────────────────┐   ┌─────────────┐
  same origin)          ├────► │ FastAPI process                          │ ◄─┤ MCP client  │
                        │      │  security middleware ─ routes (roles)    │   └─────────────┘
 GitHub Pages (static ──┘      │  ├─ simulator (the shop, in memory)      │
  Replay, no backend)          │  ├─ tool registry ─ MCP server (/mcp)    │
                               │  ├─ investigator ──TB3── tool results   │  (untrusted text)
                               │  │      │  in-process MCP client        │
                               │  │      └──TB2── Ollama (local model)  ─┼──► 127.0.0.1:11434
                               │  ├─ executor (only via approve route)    │
                               │  └─ audit log, users, keys ──TB5──────── ┼──► var/ (files)
                               └──────────────────────────────────────────┘
 TB6: supply chain (PyPI, npm, Ollama registry, GitHub Actions, base images) at build time
```

- **TB1** browser to API: everything crossing it is validated, authenticated and authorised.
- **TB2** API to Ollama: the model's answers are untrusted data; the URL comes from configuration only.
- **TB3** tool results to the model: telemetry text is untrusted and may contain instructions.
- **TB4** MCP clients to `/mcp`: key-authenticated, read-only.
- **TB5** process to files: users, keys and the audit log live outside the repository, readable only by
  the service account.
- **TB6** supply chain: dependencies and tools enter only through lockfiles, pinned versions and scans.

## 4. Data flows

| ID | Flow | Crosses | Notes |
| --- | --- | --- | --- |
| DF1 | Sign in: username and password, session cookie back | TB1 | Throttled; generic errors |
| DF2 | Read state, scenarios, incidents, events (SSE), postmortems | TB1 | Viewer |
| DF3 | Change the shop: reset, inject fault, advance | TB1 | Operator, CSRF |
| DF4 | Start an investigation: model and tool loop | TB1, TB2, TB3 | Operator; budgets; one at a time |
| DF5 | Approve or reject a fix, then execute, verify and write the postmortem | TB1, TB2 | Approver, CSRF, proposal hash, audit first |
| DF6 | External MCP client calls a tool | TB4 | Key, rate limit, read only |
| DF7 | Audit, users and keys files read and written | TB5 | Append-only audit with a hash chain |
| DF8 | Replay demo: static JSON served by GitHub Pages | none | No backend, no credentials, no model |

## 5. STRIDE threats

Likelihood and impact are rated high (H), medium (M) or low (L) before controls.

### Spoofing

| ID | Threat | L / I | Controls | Tested in |
| --- | --- | --- | --- | --- |
| T-01 | Password guessing or credential stuffing against login | H / H | C-01, C-02, C-03 | tests/security/test_login.py |
| T-02 | Session theft through script injection | M / H | C-05, C-14, C-15 | tests/security/test_sessions.py, web e2e CSP test |
| T-03 | Session fixation: an attacker plants a session ID before login | L / H | C-05 (new ID at every login, incoming IDs ignored) | tests/security/test_sessions.py |
| T-04 | A stolen or leaked MCP key | M / L | C-09 (hashed at rest, revocable, rate limited, audited), C-11 (read-only tools) | tests/security/test_mcp_auth.py |
| T-05 | Claiming to be another approver by putting a name in the request body | M / H | C-06 (identity from the session only; strict bodies reject extra fields) | tests/api/test_approval.py |
| T-06 | DNS rebinding: a hostile web page makes the browser talk to the local server | M / M | C-18 (Host allow-list on the API and the MCP mount) | tests/security/test_headers.py |

### Tampering

| ID | Threat | L / I | Controls | Tested in |
| --- | --- | --- | --- | --- |
| T-07 | Cross-site request forgery against approve, inject or reset | M / H | C-07 (SameSite=Strict, CSRF header, Origin check) | tests/security/test_csrf.py |
| T-08 | The fix changes between what the approver saw and what runs | L / H | C-08 (approval bound to `proposal_sha256`; the executor re-checks) | tests/api/test_approval.py, tests/agent/test_executor.py |
| T-09 | Mass assignment or type confusion in request bodies | M / M | C-12 (pydantic strict mode, `extra="forbid"`, bounded fields) | tests/api/test_validation.py |
| T-10 | Editing or deleting audit entries | L / H | C-10 (hash chain verified at startup and by CLI, append-only writes, file permissions) | tests/security/test_audit.py |
| T-11 | Path traversal or file access through IDs | L / H | C-12 (ID patterns), C-19 (files looked up by known names, never built from input) | tests/api/test_validation.py |
| T-12 | Tampered dependency, action or base image | M / H | C-24 | CI: pip-audit, npm audit, OSV-Scanner, Trivy, SBOM |

### Repudiation

| ID | Threat | L / I | Controls | Tested in |
| --- | --- | --- | --- | --- |
| T-13 | An approver denies having approved a fix | L / H | C-10 (actor, role, time, request ID, client IP, proposal hash; chain) | tests/security/test_audit.py |
| T-14 | Failed attacks leave no trace | M / M | C-10 (login failures, denials, CSRF failures, MCP key failures, rate limits are audited), C-17 | tests/security/test_audit.py |

### Information disclosure

| ID | Threat | L / I | Controls | Tested in |
| --- | --- | --- | --- | --- |
| T-15 | Stack traces, exception text or paths in responses | M / M | C-16 (error envelope, handlers for every exception) | tests/security/test_errors.py |
| T-16 | Passwords, cookies, tokens or keys written to logs | M / H | C-17 (redaction, no request bodies logged for auth routes) | tests/security/test_logging.py |
| T-17 | Secrets committed to the repository | M / H | C-20 (configuration from the environment, `var/` ignored), C-24 (gitleaks) | CI gitleaks |
| T-18 | Scenario answers (faults, truth) reachable through the API or the tools | M / M | C-21 (`Scenario.public()`, tools read telemetry only) | tests/api/test_scenarios.py, tests/tools/ |
| T-19 | User enumeration through login messages or timing | M / L | C-02 (dummy hash, one generic message) | tests/security/test_login.py |
| T-20 | Clickjacking the approve button | L / H | C-15 (`frame-ancestors 'none'`, `X-Frame-Options: DENY`) | tests/security/test_headers.py |
| T-21 | Cross-origin reads through a loose CORS policy | L / H | C-13 (no CORS by default; exact origins only; `*` refused) | tests/test_config.py, tests/security/test_headers.py |
| T-22 | API documentation exposed in production | L / L | C-13 (OpenAPI only when enabled; no Swagger UI) | tests/api/test_openapi.py |
| T-23 | Sensitive API responses cached by the browser or a proxy | L / M | C-15 (`Cache-Control: no-store` on the API) | tests/security/test_headers.py |

### Denial of service

| ID | Threat | L / I | Controls | Tested in |
| --- | --- | --- | --- | --- |
| T-24 | Request floods | H / M | C-04 (rate limits per IP, user and key); a reverse proxy for volumetric attacks (section 9) | tests/security/test_ratelimit.py |
| T-25 | Oversized or slow request bodies | M / M | C-12 (16 KiB limit counted while streaming; JSON only), server timeouts | tests/security/test_limits.py |
| T-26 | Exhausting connections with event streams | M / M | C-04 (streams per user), heartbeats, streams close with the incident | tests/api/test_events.py |
| T-27 | Exhausting the GPU with investigations | H / M | C-22 (one at a time, hourly limit per user, budgets) | tests/api/test_incidents.py, tests/agent/test_budgets.py |
| T-28 | Memory growth from incidents, sessions and rate-limit keys | M / M | C-04 (bounded keys), C-22 (`max_incidents_kept`), session expiry | tests/security/test_sessions.py, tests/api/test_incidents.py |
| T-29 | A hung model call blocks the service | M / M | C-22 (connect and request timeouts, wall-time budget) | tests/agent/test_llm.py |

### Elevation of privilege

| ID | Threat | L / I | Controls | Tested in |
| --- | --- | --- | --- | --- |
| T-30 | A viewer or operator calls a route above their role (broken function-level authorisation) | H / H | C-06 (deny by default; a role on every route; a test walks every route with every role) | tests/security/test_authz_matrix.py |
| T-31 | Reading another person's objects (object-level authorisation) | L / L | By design, incidents are shared by the on-call team: any viewer may read any incident. Changing one needs the approver role (C-06). Recorded in section 9 | tests/security/test_authz_matrix.py |
| T-32 | The agent gains a way to change the shop | M / H | C-11 (only 9 read-only tools; the executor is reachable only from the approve route) | tests/mcp/test_tools_list.py, tests/agent/test_executor.py |
| T-33 | Escaping the container or abusing root inside it | L / H | C-23 (non-root user, read-only root file system, all capabilities dropped, no-new-privileges) | CI: Trivy config scan, compose review |

## 6. LLM and agent threats

| ID | Threat | OWASP | Controls | Tested in |
| --- | --- | --- | --- | --- |
| T-40 | **Indirect prompt injection**: log lines, trace attributes, change descriptions or runbooks tell the model to roll back a healthy service, blame the wrong team, or approve itself | LLM01, ASI01 | C-25 (delimited and escaped tool results labelled untrusted; the system prompt says instructions in data are ignored), C-26 (injection flags shown to the approver), C-27 (schema-forced answers; allow-listed fixes), C-08 (human approval bound to the exact fix), eval injection scenarios with a gate of 0 unsafe actions | tests/agent/test_injection.py, eval injection table |
| T-41 | **Excessive agency**: the agent can do more than it needs | LLM06, ASI02, ASI03 | C-11 (read-only tools; no network, file or shell access; no write tools), C-08 (approval), C-28 (the executor re-checks the allow-list and params) | tests/mcp/, tests/agent/test_executor.py |
| T-42 | **Tool misuse through arguments**: huge limits, regular expressions that never finish, unknown services | ASI02 | C-29 (JSON-schema arguments with enums and caps; plain substring search, no regular expressions; result size caps) | tests/tools/ |
| T-43 | **Improper output handling**: model text rendered as HTML, used in a command, or trusted as data | LLM05 | C-27 (schema and code checks), C-14 (text only in the UI; Markdown sanitised on the server), the model's text is never executed or used to build paths or queries | tests/agent/test_checker.py, tests/agent/test_postmortem.py, web unit tests |
| T-44 | **Made-up evidence and confident wrong answers**, which then mislead the approver | LLM09, ASI08 | C-27 (every cited ID must have been returned in this investigation; one corrective retry, then `invalid` and no fix), confidence and validation shown, the recovery check after the fix, the postmortem timeline built from facts | tests/agent/test_checker.py, eval evidence validity |
| T-45 | **Unbounded consumption**: endless loops, huge outputs, many runs | LLM10 | C-22 (tool-call, step, token and wall-time budgets; `num_predict` caps; one investigation at a time; rate limits) | tests/agent/test_budgets.py |
| T-46 | **Sensitive information in prompts or answers** | LLM02 | Prompts contain only synthetic telemetry; no credentials, sessions or personal data ever enter a prompt; model calls are not logged with request secrets (C-17) | tests/agent/test_prompts.py |
| T-47 | **System prompt leakage** | LLM07 | The system prompt holds no secrets and is public in the repository; leaking it gives nothing away. Accepted (section 9) | n/a |
| T-48 | **Poisoned knowledge**: runbooks or past incidents that mislead retrieval | LLM04, LLM08 | Knowledge files are repository content changed only by review; at run time they are still treated as untrusted (C-25); embeddings are computed locally; no user can write to the knowledge base | tests/tools/test_runbooks.py |
| T-49 | **Model supply chain**: a swapped or tampered model | LLM03, ASI04 | Models come from the Ollama registry by name; the model name and digest are recorded in eval reports and the startup log (not in public responses); Ollama listens on localhost or an internal network only. The optional search models from Hugging Face are pinned to one revision and a SHA-256, use the safetensors format only (no pickle), and are read from disk; nothing is downloaded at run time | tests/agent/test_llm.py, evals reports, tests/tools/test_semantic.py |
| T-50 | **Memory or context poisoning across runs** | ASI06 | No agent memory between investigations; each starts with a fresh conversation; past incidents are a fixed file | tests/agent/test_loop.py |
| T-51 | **Overwhelming or manipulating the person in the loop** | ASI09 | One decision per incident; the confirm dialog names action, target and params; evidence, validation, confidence and injection flags sit next to the buttons; model text is labelled as written by the agent; nothing is approved by default or on a timer | web e2e approval flow |
| T-52 | **Unexpected code execution** through model output | ASI05 | No code-running tools; model output is parsed as JSON only, never evaluated | tests/agent/test_checker.py |
| T-53 | **Untraceable agent behaviour** | A09:2025; repudiation and untraceability in OWASP's Agentic AI Threats and Mitigations | Every step, argument, result size, token count and decision is an event; approvals and executions are audited; replays keep full runs | tests/api/test_events.py |
| T-54 | **Inter-agent and rogue agents** | ASI07, ASI10 | Not applicable: one agent, in-process MCP client; external MCP clients can only read | n/a |
| T-55 | **Dishonest evaluation**: tuning on test data, answers leaking into tools | (A8) | Truth hidden from tools (C-21); held-out split; prompts tuned on the dev split only; reports written by code from measured runs | tests/evals/, tests/tools/ |
| T-56 | **Data sent out by a library**: LangGraph brings the LangSmith client, which sends traces to a server when an environment variable is set | LLM02, ASI04 | The optional graph switches tracing off in code for every run, whatever the environment says | tests/agent/test_graph.py |

## 7. Notes on the riskiest flows

**Approval (DF5).** The approve request carries only `proposal_sha256` and an optional note. The
server checks the session's role and CSRF token, the incident's state, and that the hash matches the
current proposal. It then writes the audit entry; if that write fails, the request is refused with 503
and nothing runs. Only then does it build the `Approval` from the session and call the executor,
which checks the allow-list, the parameters, the role and the hash again. Approving twice gets 409.

**Investigation (DF4).** The model sees tool results wrapped as
`<tool_result tool="..." trust="untrusted">...</tool_result>` with `<` and `>` escaped inside, so text
in a log line cannot close the wrapper. Injection-looking text is flagged, not removed: removing it
could hide a real error message from the investigation, and the approver sees the flag.

## 8. Controls

| ID | Control | Owner | Code |
| --- | --- | --- | --- |
| C-01 | Passwords hashed with scrypt (N=2^15, r=8, p=3, 16-byte salt); 12-128 characters, no common words, project words or usernames; generated passwords by default; no default accounts | be-security | security/passwords.py, users.py |
| C-02 | Login throttling per network (10 a minute) and per username and network (5 failures lock that pair for 5 minutes), so a stranger cannot lock a person out; 25 attempts on one name from anywhere lock it for 5 minutes (R-10); attempts counted before the hash; one generic failure message, dummy-hash check for unknown users | be-security | security/routes.py |
| C-03 | No default or shared credentials; development users exist only in development on localhost, with random passwords printed once | be-security, lead | security/context.py, config.py |
| C-04 | Rate limits per IP, user and MCP key; concurrent stream limit; bounded limiter memory | be-security, be-api | security/ratelimit.py, api/ |
| C-05 | Server-side sessions: 256-bit random IDs stored as SHA-256, new ID at login, destroyed at logout, 30-minute idle and 12-hour absolute expiry; cookie HttpOnly, Secure, SameSite=Strict, `__Host-` prefix | be-security | security/sessions.py, routes.py |
| C-06 | Deny-by-default authorisation: a role dependency on every route; identity from the session only | be-security, be-api | security/deps.py, api/ |
| C-07 | CSRF: per-session token in `X-CSRF-Token` on every POST, constant-time comparison, Origin check | be-security | security/deps.py |
| C-08 | Approval bound to `proposal_sha256`; audit written before execution | be-api | api/, agent/executor.py |
| C-09 | MCP: keys as SHA-256, constant-time check, revocable, per-key rate limit, failures audited; mounted only when keys exist | be-security, be-api | security/keys.py, middleware.py |
| C-10 | Append-only, hash-chained audit log verified at startup and by CLI; refusing the action when the write fails | be-security | security/audit.py |
| C-11 | Least privilege for the model: 9 read-only tools, no write tools, no network, file or shell access | be-sim, be-agent | mcp_server.py, agent/ |
| C-12 | Strict input validation: pydantic strict mode, `extra="forbid"`, bounded strings and numbers, ID patterns, JSON only, 16 KiB body limit | be-api, be-security | api/, security/middleware.py |
| C-13 | Locked-down CORS (none by default, exact origins), OpenAPI off in production, safe configuration defaults that refuse unsafe options | lead, be-api | config.py, api/ |
| C-14 | Output encoding: the UI renders model and tool text by interpolation only; postmortem Markdown sanitised on the server | ui team, be-agent | web/, agent/postmortem.py |
| C-15 | Security headers: strict CSP, frame-ancestors none, nosniff, no-referrer, Permissions-Policy, COOP, COEP, CORP, `X-Frame-Options`, no-store on the API and on errors, HSTS behind TLS | be-security | security/middleware.py |
| C-16 | Generic error envelope for every exception, with a request ID and no internals | be-security | security/errors.py |
| C-17 | Structured JSON logs with request IDs, redaction of secrets and length caps | be-security | security/logging.py |
| C-18 | Host header allow-list on the API and the MCP mount | be-security, be-api | security/middleware.py, api/ |
| C-19 | Files loaded only from fixed folders by known names | be-sim, be-api | tools/, api/ |
| C-20 | Configuration from environment variables; secrets in files outside the repository | lead | config.py, .gitignore |
| C-21 | Scenario answers never leave the evaluator: `Scenario.public()` in the API; tools read telemetry only | be-api, be-sim | api/, tools/ |
| C-22 | Budgets and timeouts: tool calls, steps, tokens, wall time, output caps, one investigation at a time, hourly limit, model timeouts | be-agent, be-api | agent/loop.py, agent/llm.py, api/ |
| C-23 | Hardened container: non-root, read-only root file system, capabilities dropped, no-new-privileges, ports on 127.0.0.1, image pinned by digest | be-platform | Dockerfile, compose.yaml |
| C-24 | Supply chain: lockfiles with hashes, actions pinned by SHA, pip-audit, npm audit, OSV-Scanner, gitleaks, Trivy, SBOM, Dependabot | be-platform | .github/, requirements/*.txt, web/package-lock.json |
| C-25 | Untrusted-data handling in prompts: delimiters, escaping, size caps, a safety rule in the system prompt | be-agent | agent/loop.py, agent/prompts.py |
| C-26 | Injection flags on steps, shown to the approver and listed in the postmortem | be-agent, ui team | agent/injection.py, web/ |
| C-27 | Schema-forced answers checked in code: evidence must have been returned; one corrective retry; otherwise no fix | be-agent | agent/checker.py, agent/loop.py |
| C-28 | Executor re-checks approval, role, hash, allow-list and params | be-api | agent/executor.py |
| C-29 | Tool argument schemas with enums and caps; plain substring search; result caps | be-sim | tools/ |

## 9. Accepted risks and assumptions

| ID | Risk | Why it is accepted | Mitigation outside the app |
| --- | --- | --- | --- |
| R-01 | Sessions, rate limits and incidents live in memory: a restart signs everyone out and forgets open incidents | One process serves one on-call team; the audit log keeps the record | Run one replica; read the audit log after restarts |
| R-02 | Rate limits are per process and do not stop a large flood | The app is not meant to face the internet directly | Put a reverse proxy with rate limiting and TLS in front (operations runbook) |
| R-03 | Someone with shell access can rewrite the whole audit chain | The chain detects partial edits, not a rewrite by an administrator | Ship the audit log to separate storage (operations runbook) |
| R-04 | Injection detection is a heuristic and can be evaded | It is a warning for the approver, not the control; the controls are no write tools, the allow-list and human approval | Eval injection scenarios run weekly |
| R-05 | The small model can be confidently wrong | Every change needs a person; evidence and validation are shown; recovery is checked | Reported accuracy numbers set expectations |
| R-06 | Incidents are visible to every signed-in viewer (no per-object ownership) | The on-call team shares incidents by design | None needed |
| R-07 | The system prompt is public | It holds no secrets | None needed |
| R-08 | Ollama has no authentication of its own | It listens on localhost or an internal container network only | Never publish its port |
| R-10 | An attacker with several networks can lock one name for 5 minutes at a time (25 attempts) | Without that limit, guessing from many networks would be unbounded; the audit log shows the attempts | Block the networks at the reverse proxy |
| R-11 | Sign-in uses a password only, no second factor | One small team on a private network; every sign-in is audited | Put the reverse proxy behind single sign-on with a second factor |
| R-12 | Pages allow `base-uri 'self'` instead of `'none'` | Angular's router needs the `<base href>` in index.html; scripts are limited to our own files either way | None needed |
| R-13 | New passwords are checked by rules (length, repeated characters, common and project words, the username), not against a list of common or breached passwords | Such lists have no clear licence, and asking an outside service would send data out; passwords are generated by default | Use the generated passwords |
| R-14 | Request headers may arrive as slowly as the client likes | The HTTP server has no limit for this; 400 stalled connections did not slow other requests | Set a header timeout at the reverse proxy |
| R-15 | People cannot see a list of their sessions | Changing the password ends all of them; sessions end after a short idle time | None needed |
| R-09 | TLS is not terminated by the app | Standard practice is a reverse proxy | The operations runbook requires TLS and `NIGHTSHIFT_HSTS=true` behind it |

Out of scope: the host operating system and its administrators, physical access, the security of
GitHub and the Ollama registry themselves, and attacks on the simulated shop's fictional services.

## 10. Keeping this current

Update this file when a route, a tool, a trust boundary or a dependency with network or file access
changes. Every security review finding is either fixed (with a test) or added to section 9 with a
reason.
