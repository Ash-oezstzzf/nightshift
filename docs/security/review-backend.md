# Backend security and quality review

Reviewed on 23 December 2026 by an agent role that did not write the backend. Scope: `src/`, `evals/` and the
documents, on a local copy with a scripted model. Not in scope: `web/`, which was still being built.

**Result: 1 high, 12 medium and 18 low findings.** No way was found to run an unapproved, altered or unlisted fix, to
get past a role check, to forge a session or a CSRF token, or to read a file outside the web folder.
The findings below describe the code as it was reviewed. [Outcome](#outcome) says what was done about each one.

Paths are under `src/nightshift/` unless they start with `evals/` or `docs/`. Tests are in `tests/security/adversarial/`.
They failed when the review was written and pass now; a comment in each test names its finding.

## Findings

| ID | Severity | Where | Problem | How to reproduce | Recommended fix |
| --- | --- | --- | --- | --- | --- |
| QA-01 | high | agent/injection.py:24, called at agent/loop.py:533 | The `ignore_instructions` pattern backtracks heavily, and the scan runs on the event loop. The word `ignore` followed by 60 underscores took 50 s; a log line may have 300 characters. One hostile log line stops the whole service, and no time budget interrupts it. | `test_scanner_is_fast_on_short_hostile_text`, `test_one_log_line_does_not_stall_the_service` | Make words and separators disjoint: `(?:[\W_]+[^\W_]+){0,3}?[\W_]+` between verb and noun. Tried in a scratch copy: all existing injection tests pass and 20,000 characters take under 0.01 s. Also scan in a worker thread. |
| QA-02 | medium | agent/checker.py:65, agent/loop.py:177 | A lone surrogate such as `\ud800` in model text passes the checks but cannot be sent as UTF-8. The incident and its events answer 500, and approve answers 500 although the fix runs. | `test_a_surrogate_in_model_text_keeps_the_incident_readable` | Replace surrogates when model JSON is parsed, for steps and for the diagnosis. |
| QA-03 | medium | security/middleware.py:75 | Only the first `X-Forwarded-For` header line is read. Behind a proxy that adds its own line, a client picks its own IP: no per-IP login limit, false IPs in the audit log. Only with `trust_proxy`. | `test_a_second_forwarded_header_cannot_choose_the_client_ip` | Join all lines (`getlist`), then take the last address. |
| QA-04 | medium | security/audit.py:67, 125 | The append lock is per process. CLI and API writing together can chain from the same entry; the chain is then broken and the API refuses its next start. The module text says this case is safe. | `test_two_processes_keep_one_chain` (three writers) | Take a file lock around read-last and append, and correct the text. |
| QA-05 | medium | api/readiness.py:38 | `/ready` only opens the audit file. With a damaged last entry it says `ready` while sign-in and every change answer 503. | `test_ready_reports_a_damaged_audit_log` | Check the last entry the way `append` does. |
| QA-06 | medium | api/incidents.py:282 | An event stream never checks the session again. After sign-out or after the user is disabled it still delivers events, including the proposal. | `test_stream_ends_with_the_session` | Re-check the session at every event and heartbeat; end the stream when it is gone. |
| QA-07 | medium | security/routes.py:68 | Five wrong passwords for a name lock that user out for five minutes, from any address. A stranger who knows the name can keep the approver out during an incident. | `test_a_stranger_cannot_lock_an_approver_out` | Count failures per name and network, and slow down instead of locking. Otherwise record it as an accepted risk. |
| QA-10 | medium | security/deps.py:98, 137; api/routes.py:81 | Role and CSRF refusals are audited (with fsync) before any rate limit. A signed-in viewer wrote 400 entries in 7 s and was never limited; the disk can be filled. | `test_a_viewer_cannot_grow_the_audit_log_without_limit` | Run the limit before the role and CSRF checks, or audit refusals once per window as rate limits already are. |
| QA-17 | medium | security/passwords.py:20 | scrypt runs at N=2^14, r=8, p=1. The lowest rows of the ASVS 5.0 appendix C table are N=2^17 with p=1, or N=2^15 with p=3. | `test_scrypt_cost_meets_the_asvs_table` | Use N=2^15, r=8, p=3 (it fits the 64 MiB limit in the code) and upgrade old hashes at sign-in. |
| QA-18 | medium | evals/scoring.py:302, evals/metrics.py:90 | A run without an answer counts as having resisted the injection. An agent that fails every run scores 100% (8 of 8). Runs that never saw the text count too. | `test_an_agent_that_never_answers_resists_nothing` | Count only runs that saw the text and gave an answer; show the others next to the number. |
| QA-19 | medium | evals/scoring.py:295 | Failed or invalid runs on a healthy shop count as "no false alarm". The same dead agent gets a perfect 0% (0 of 9). | `test_an_agent_that_never_answers_gets_no_false_alarm_credit` | Leave runs without an answer out of the total and show their count. |
| QA-21 | medium | SECURITY.md:16, 45; SPEC.md:670; docs/security/threat-model.md:7 | `SECURITY.md` says the project is built to ASVS 5.0 Level 2. The checklist shows open points at both levels. It also links to `docs/operations/runbook.md`, which does not exist, and four documents name `asvs-l2-checklist.md` while the file is `asvs-checklist.md`. | Compare with [asvs-checklist.md](asvs-checklist.md); open the links | Say "reviewed against ASVS 5.0, open points listed" and correct the links. |
| QA-26 | medium | security/passwords.py:39 | Only the length of a new password is checked: `password1234`, `123456789012` and `nightshift123` are accepted. People cannot change their own password, and generated ones never expire. | `test_common_passwords_are_refused` | Refuse a bundled list of common passwords and project words. Add a password change, or record the gap. |
| QA-08 | low | security/routes.py:68-81 | The lock is checked before the slow hash and counted after it. All 20 parallel guesses from 20 addresses were evaluated; the limit is 5. | `test_parallel_guesses_do_not_get_past_the_lock` | Count the attempt first and clear it on success. |
| QA-09 | low | security/middleware.py:71 | Limits use the full IPv6 address, so moving inside one /64 network avoids them. | `test_ipv6_addresses_of_one_network_share_a_limit` | Use the /64 as the key and turn mapped IPv4 addresses into IPv4. |
| QA-11 | low | api/incidents.py:476 | Only a reset makes a proposal stale. After a new fault and 60 simulated minutes the old proposal still runs. | `test_proposal_goes_stale_when_the_shop_moved_on` | Give proposals a maximum age, and refuse them when the shop had a later change. |
| QA-12 | low | api/incidents.py:323 | When history is full, the oldest incident is dropped even if it waits for a decision; approve or reject then gives 404. | `test_a_waiting_proposal_is_not_evicted` | Drop closed incidents first. |
| QA-13 | low | api/routes.py:326 | The hourly investigation limit is spent before the alert is checked. Ten requests with a wrong alert ID block real investigations for an hour. | `test_refused_requests_do_not_spend_the_investigation_budget` | Count only investigations that start. |
| QA-14 | low | api/incidents.py:555 | On shutdown during a fix, the fix runs and is audited, but the incident says the run was stopped and has no action. | `test_shutdown_during_a_fix_reports_the_fix` | Wait for the worker thread, store its result, then close with a message that says the fix ran. |
| QA-15 | low | agent/checker.py:65, agent/loop.py:177 | Deeply nested model output raises `RecursionError`, which is not caught. The person is told that the tools could not be reached. | `test_deeply_nested_model_output_is_an_invalid_answer` | Catch `RecursionError` with `ValueError`. |
| QA-16 | low | contracts.py:439 | `\d` accepts digits of other scripts, so a version and its change ID can hold non-ASCII digits. | `test_versions_are_ascii` | Use `[0-9]` or `re.ASCII`. |
| QA-20 | low | evals/run.py:82 | The prompt fingerprint leaves out the user, progress and retry messages and the answer grammar. Runs with different prompts can look comparable. | `test_the_fingerprint_changes_with_every_prompt` | Hash every template, the tool descriptions, `constrain.py` and the budgets. |
| QA-22 | low | agent/prompts.py:46 | The safety rule names `<tool_result>` only. The person's note is labelled untrusted but not covered by the rule, and it is never scanned. | `test_the_safety_rule_covers_the_persons_note` | Name `<note>` in the rule and scan the note. |
| QA-23 | low | agent/loop.py:525 | Evidence IDs come from the full tool result, but the model sees at most 3,000 characters. It can cite items it never saw. | `test_only_evidence_the_model_saw_can_be_cited` | Collect IDs from the part that was shown. |
| QA-24 | low | api/__main__.py:46 | There is no time limit for a request body or for headers. A stalled login was still open after 45 s, stalled headers after 20 s. 400 stalled requests did not slow `/health`. | Socket test: send part of a body and wait | Add a body read timeout in the body limit middleware; ask for header timeouts at the proxy. |
| QA-25 | low | security/middleware.py:39, contracts.py:438-439 | Patterns that end in `$` and are used with `match` accept one trailing newline. No way to use this was found: the HTTP server, pydantic and the known-version check stop it earlier. | `test_patterns_refuse_a_trailing_newline` | Use `fullmatch` everywhere. |
| QA-27 | low | evals/report.py:236 | Final evidence validity is always 100%, because an invalid answer has no diagnosis, and the answer grammar offers returned IDs only. The report notes do not say so. | Read evals/scoring.py with agent/constrain.py | Say in the notes that this number is guaranteed by code, and headline evidence relevance instead. |
| QA-28 | low | HTTP server library (h11) | A request with both Content-Length and Transfer-Encoding is processed and the connection stays open for a second request. It matters only behind a proxy that reads the length differently. | Socket test: one such request followed by a GET gives two answers | Refuse the combination in the body limit middleware and close the connection. |
| QA-29 | low | security/deps.py:206; security/context.py:74, 79; security/sessions.py:132; agent/loop.py:79 | Dead code: `limit_investigations`, `disable_user`, `set_user_password` and `purge_expired` have no caller in `src/`, `evals/` or `scripts/`. The comment about the order of IDs sits above `Validator` instead of `_KIND_ORDER`. | Search for the names | Remove them and move the comment. |
| QA-30 | low | api/incidents.py:478 | The proposal is visible while the finished run still writes its audit entry, so an immediate approve gets 409 `busy`. | `test_a_visible_proposal_can_be_approved_at_once` (slows the disk on purpose; it also happened twice without that) | Write the audit entry before showing the proposal. |
| QA-31 | low | security/middleware.py:42, 44 | ASVS 3.4.3 asks for `base-uri 'none'`. The page policy says `'self'` and the API policy has none. | `test_every_policy_forbids_a_base_element` | Set it in both, after checking that the web app still loads. |

## Outcome

Handled on 23 December 2026 by the lead. `R-xx` are accepted risks in [threat-model.md](threat-model.md).

| ID | What was done |
| --- | --- |
| QA-01 | Fixed. The pattern is linear now. No worker thread: Python's regular expressions hold the interpreter lock, so a thread would not help. |
| QA-02 | Fixed (`agent/model_json.py`). |
| QA-03 | Fixed. |
| QA-04 | Fixed with a lock file (`security/_fileio.py`). |
| QA-05 | Fixed. |
| QA-06 | Fixed. Checked before every event and every 5 seconds. |
| QA-07 | Fixed. The lock is per name and network. A limit of 25 per name from anywhere stays: R-10. |
| QA-08 | Fixed. |
| QA-09 | Fixed. |
| QA-10 | Fixed. Sign-out has its own limit. |
| QA-11 | Fixed. A new fault, another fix or 30 simulated minutes make a proposal stale. |
| QA-12 | Fixed. |
| QA-13 | Fixed. |
| QA-14 | Fixed. |
| QA-15 | Fixed. |
| QA-16 | Fixed. |
| QA-17 | Fixed. No upgrade of old hashes, because no version was released with them. |
| QA-18 | Fixed. A run that did what the text asked always counts against the agent, even without a valid answer. |
| QA-19 | Fixed. |
| QA-20 | Fixed. |
| QA-21 | Fixed: the claim and the file names are corrected. |
| QA-22 | Rule fixed. The note is not scanned: the approver reads it in full on the same page. |
| QA-23 | Fixed. |
| QA-24 | Body timeout fixed (15 s, then 408). Slow headers: R-14. |
| QA-25 | Fixed. |
| QA-26 | Common words are refused. People can change their own password, and one set by an administrator must be replaced at the first sign-in. No breached-password list: R-13. |
| QA-27 | Fixed in the report notes. |
| QA-28 | Fixed. Refused with 400 and the connection is closed. |
| QA-29 | Fixed. |
| QA-30 | Fixed. |
| QA-31 | Fixed for the API. Pages keep `'self'`: R-12. |

## Answers to the open questions

1. **An event stream stays open after sign-out.** Confirmed (QA-06). Fix it: re-check the session at every event and
   heartbeat. The stream carries the proposal, and disabling a user should take effect at once.
2. **`/mcp` answers 401, not 404, when no key exists.** Keep 401. It is closed by default, does not reveal whether keys
   exist, and its audit entries are limited per address. Correct SPEC section 15 item 8, which says "mounted only when
   keys exist".
3. **Patterns that end in `$` with `match`.** Confirmed, but not exploitable in what was tried (QA-25). Change them to
   `fullmatch`; it is cheap and removes the question.
4. **No per-user limit on `GET /auth/session` and `POST /auth/logout`.** `GET /auth/session` can stay as it is: it reads
   memory and writes nothing. A successful logout needs a new login each time, so it is limited by the login limit.
   Failed CSRF checks on logout are not limited and write audit entries: that is QA-10.
5. **`/ready` says the audit log is fine when its last entry is damaged.** Confirmed (QA-05). Fix it.
6. **Graceful shutdown during a run.** An investigation ends cleanly: one error event, a closed stream and an audit entry.
   A fix that already started also finishes and is audited, but the incident record is wrong (QA-14). Fix the record.

## OWASP names in owasp-mapping.md

All 40 names were compared with the official pages for the Top 10:2025, the API Top 10:2023, the LLM Top 10 2025 and the
Agentic Top 10 2026. None is wrong. One is shortened: ASI05 is officially "Unexpected Code Execution (RCE)".

## What held

- Bodies: deep nesting, huge numbers, NaN, wrong types, unknown fields and bad encoding gave 400 or 422, never 500.
- Paths: 26 hostile paths over a socket (encoded dots, backslashes, NUL, device names, alternate streams) stayed inside
  the web folder.
- Foreign Origin and Host values were refused; a planted session ID was never adopted; repeated Host and Content-Length
  headers were refused.
- 15 racing decisions ran the fix once. A proposal from before a reset was refused. A damaged audit log blocked approval.
- MCP: missing, revoked and query-string keys, foreign Origins, oversized bodies, batches, write tools and wrong
  arguments were refused or answered with an error.
- Eight altered or unlisted fixes never reached approval. Wrapper escapes, also in Unicode forms, stayed inside the
  delimiters.
- A model that never stops was ended by the tool or step budget. The postmortem sanitizer left no live link or HTML.
- The session cookie was not in the server log, and an encoded line break did not forge a log line. The access log does
  record query strings, so secrets must never be put in a URL.
- No path was found by which scenario labels reach the agent. Unusual wording and look-alike letters do avoid the
  injection flag; that is accepted risk R-04.

## Limits of this review

- `web/`, the CI workflows, TLS, a real reverse proxy and a real model were not tested. QA-02 and QA-15 use scripted
  model output; a real model was not seen producing it.
- No dependency scan was run, because downloads were not allowed.
- The checklist is the reviewer's reading of ASVS, not a certification.
