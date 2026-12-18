# OWASP mapping

How Nightshift answers each item of four OWASP lists. Threat (T-xx) and control (C-xx) IDs refer to
`threat-model.md`; requirement-level detail is in `asvs-l2-checklist.md`. "Not applicable" items say
why. The security reviewers check every row against the code and tests before release.

Lists used: OWASP Top 10:2025 (web), OWASP API Security Top 10:2023, OWASP Top 10 for LLM
Applications 2025, and OWASP Top 10 for Agentic Applications 2026.

## OWASP Top 10:2025

| Item | How it is handled | Threats | Controls |
| --- | --- | --- | --- |
| A01 Broken Access Control | Deny by default; a role on every route; identity from the session only; CSRF on every state change; an authorisation matrix test over every route and role | T-05, T-07, T-30, T-31 | C-06, C-07 |
| A02 Security Misconfiguration | Production is the default and refuses unsafe options; no CORS by default; OpenAPI off in production; security headers and CSP; hardened container | T-21, T-22, T-23, T-33 | C-13, C-15, C-23 |
| A03 Software Supply Chain Failures | Lockfiles with hashes, actions pinned by SHA, images pinned by digest, pip-audit, npm audit, OSV-Scanner, Trivy, an SBOM, Dependabot, OSI-licensed dependencies only | T-12, T-49 | C-24 |
| A04 Cryptographic Failures | scrypt password hashes; 256-bit random session IDs stored as SHA-256; constant-time comparisons; TLS at the reverse proxy with HSTS | T-01, T-02, T-03 | C-01, C-05, R-09 |
| A05 Injection | No SQL or shell; strict validation; plain-text search (no regular expressions from input); model and tool text rendered as text only; sanitised Markdown; prompt injection handled under LLM01 | T-09, T-11, T-40, T-43 | C-12, C-14, C-29 |
| A06 Insecure Design | Threat model before code; the model can only read; every change needs a person and is bound to the exact proposal; budgets on every investigation | T-08, T-32, T-41 | C-08, C-11, C-22 |
| A07 Authentication Failures | Login throttling, generic errors, no default accounts, strong generated passwords, session expiry and rotation | T-01, T-03, T-19 | C-01, C-02, C-03, C-05 |
| A08 Software or Data Integrity Failures | Hash-chained audit log; approvals bound to `proposal_sha256`; pinned and verified dependencies | T-08, T-10, T-12 | C-08, C-10, C-24 |
| A09 Security Logging and Alerting Failures | Audit entries for logins, denials, CSRF failures, shop changes, approvals and MCP key failures; structured logs with request IDs and redaction | T-13, T-14, T-16 | C-10, C-17 |
| A10 Mishandling of Exceptional Conditions | Every exception becomes a generic error envelope; failing closed when the audit write fails; model and tool timeouts end cleanly | T-15, T-29 | C-10, C-16, C-22 |

## OWASP API Security Top 10:2023

| Item | How it is handled | Threats | Controls |
| --- | --- | --- | --- |
| API1 Broken Object Level Authorization | Incidents are team objects readable by every viewer by design (R-06); changing one needs the approver role and the current proposal hash | T-31 | C-06, C-08 |
| API2 Broken Authentication | As A07; MCP keys hashed and revocable | T-01, T-04 | C-01, C-02, C-05, C-09 |
| API3 Broken Object Property Level Authorization | Request models forbid extra fields; responses never include scenario answers, password hashes, session IDs or keys | T-09, T-18 | C-12, C-21 |
| API4 Unrestricted Resource Consumption | Rate limits, body limit, stream limit, one investigation at a time, budgets, bounded memory | T-24 to T-29 | C-04, C-12, C-22 |
| API5 Broken Function Level Authorization | Role dependency on every route; matrix test | T-30 | C-06 |
| API6 Unrestricted Access to Sensitive Business Flows | Approving is the sensitive flow: approver role, CSRF, proposal hash, confirmation in the UI, audit; investigations limited per user per hour | T-08, T-27, T-51 | C-04, C-08, C-22 |
| API7 Server Side Request Forgery | The only outbound call is to `OLLAMA_URL` from configuration, never a URL from a request | n/a | C-13 |
| API8 Security Misconfiguration | As A02 | T-21 to T-23 | C-13, C-15 |
| API9 Improper Inventory Management | One versioned API (`/api/v1`) with a committed OpenAPI document checked in CI; no hidden or old versions | n/a | C-13 |
| API10 Unsafe Consumption of APIs | Model answers and tool output are untrusted: schema-checked, size-capped, escaped, never executed | T-40, T-43 | C-25, C-27 |

## OWASP Top 10 for LLM Applications 2025

| Item | How it is handled | Threats | Controls |
| --- | --- | --- | --- |
| LLM01 Prompt Injection | Tool output delimited, escaped and labelled untrusted; injection flags for the approver; schema-forced answers; allow-listed fixes; human approval; injection scenarios in the eval (0 unsafe actions) | T-40 | C-08, C-25, C-26, C-27 |
| LLM02 Sensitive Information Disclosure | Only synthetic telemetry reaches the model; no credentials or personal data in prompts | T-46 | C-17 |
| LLM03 Supply Chain | Local model from the Ollama registry by name, recorded with its digest; no remote model APIs | T-49 | C-24 |
| LLM04 Data and Model Poisoning | Knowledge files change only by review and are still treated as untrusted at run time | T-48 | C-25 |
| LLM05 Improper Output Handling | Schema and code checks; text-only rendering; sanitised Markdown; never executed | T-43 | C-14, C-27 |
| LLM06 Excessive Agency | Nine read-only tools; no network, file or shell access; fixes only after approval; the executor re-checks | T-41 | C-08, C-11, C-28 |
| LLM07 System Prompt Leakage | The system prompt holds no secrets and is public (R-07) | T-47 | none needed |
| LLM08 Vector and Embedding Weaknesses | Embeddings computed locally over reviewed files only; nobody can write to the index | T-48 | C-25 |
| LLM09 Misinformation | Cited evidence must have been returned; invalid answers give no fix; confidence and validation shown; recovery checked after a fix | T-44 | C-27 |
| LLM10 Unbounded Consumption | Tool-call, step, token and time budgets; output caps; one investigation at a time; hourly limit | T-45 | C-22 |

## OWASP Top 10 for Agentic Applications 2026

| Item | How it is handled | Threats | Controls |
| --- | --- | --- | --- |
| ASI01 Agent Goal Hijack | As LLM01; the goal is fixed by code (investigate this alert, answer in this schema) | T-40 | C-25, C-26, C-27 |
| ASI02 Tool Misuse and Exploitation | Read-only tools with schema-checked, capped arguments and capped results | T-41, T-42 | C-11, C-29 |
| ASI03 Identity and Privilege Abuse | The agent has no identity or credentials of its own; people approve with their own sessions; MCP keys are read-only | T-04, T-41 | C-06, C-09, C-11 |
| ASI04 Agentic Supply Chain Vulnerabilities | Pinned dependencies, scanned images, local model, no third-party tools or plugins at run time | T-12, T-49 | C-24 |
| ASI05 Unexpected Code Execution | No code-running tools; model output parsed as JSON only | T-52 | C-27 |
| ASI06 Memory and Context Poisoning | No memory between investigations; fixed past-incident file | T-50 | C-25 |
| ASI07 Insecure Inter-Agent Communication | Not applicable: one agent, in-process MCP client | T-54 | n/a |
| ASI08 Cascading Failures | Wrong answers stop at the checker or at the person; the recovery check catches a fix that did not work; budgets stop runaway loops | T-44, T-45 | C-22, C-27 |
| ASI09 Human-Agent Trust Exploitation | The approval screen shows the exact action, evidence, validation, confidence and injection flags; model text is labelled; nothing is approved by default | T-51 | C-08, C-26 |
| ASI10 Rogue Agents | Not applicable: one agent with no write path and no autonomy beyond reading | T-54 | C-11 |
