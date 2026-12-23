# OWASP ASVS 5.0 checklist, Levels 1 and 2

Checked on 23 December 2026 against the official ASVS 5.0.0 English text
(<https://github.com/OWASP/ASVS/tree/v5.0.0/5.0>). Requirement texts are short paraphrases; the official text decides.

**Result: no requirement is open, but 17 are accepted risks instead of met**, 6 of them at Level 1. The table was updated
after the review findings were fixed. A status of `met` means the named line was read or the named test exists and passed in this review.
`QA-xx` findings are in [review-backend.md](review-backend.md), `R-xx` accepted risks in
[threat-model.md](threat-model.md). The rows about `web/` were checked on 23 December 2026, after it was built.
Line numbers are those of the reviewed code and move when it changes.

| Level | met | not met | accepted risk | not applicable | total |
| --- | --- | --- | --- | --- | --- |
| 1 | 44 | 0 | 6 | 20 | 70 |
| 2 | 92 | 0 | 11 | 80 | 183 |
| 1 and 2 | 136 | 0 | 17 | 100 | 253 |

## V1 Encoding and sanitization

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 1.1.1 | 2 | Decode input once, before checking it | met | One JSON parse per body, then strict models: `src/nightshift/api/models.py:34`; `tests/security/adversarial/test_http.py::test_malformed_and_confused_bodies_are_refused` |
| 1.1.2 | 2 | Encode output last, right before its consumer | met | `src/nightshift/agent/postmortem.py:93`; `src/nightshift/security/logging.py:110` |
| 1.2.1 | 1 | Encode for the exact output context | met | `src/nightshift/agent/postmortem.py:93`; `tests/security/adversarial/test_agent_safety.py::test_sanitised_text_holds_no_live_markup` |
| 1.2.2 | 1 | Encode untrusted parts of URLs, allow safe schemes only | met | URLs in model text are defanged: `src/nightshift/agent/postmortem.py:68`; `tests/security/adversarial/test_agent_safety.py::test_sanitised_text_holds_no_live_markup` |
| 1.2.3 | 1 | Encode when building JavaScript or JSON | met | JSON comes from serialisers only: `src/nightshift/api/routes.py:375`; no script is generated |
| 1.2.4 | 1 | Parameterised database queries | not applicable | No database: grep of `src/` finds none |
| 1.2.5 | 1 | No operating system command injection | not applicable | grep of `src/` finds no subprocess or shell call |
| 1.2.6 | 2 | No LDAP injection | not applicable | No LDAP |
| 1.2.7 | 2 | No XPath injection | not applicable | No XPath |
| 1.2.8 | 2 | Safe LaTeX processing | not applicable | No LaTeX |
| 1.2.9 | 2 | Escape regular expression characters in input | not applicable | Input is never used as a pattern: `src/nightshift/tools/telemetry.py:136` |
| 1.3.1 | 1 | Sanitise rich HTML input | not applicable | No HTML is accepted |
| 1.3.2 | 1 | No dynamic code execution | met | grep of `src/` finds no eval, exec or pickle; model output is parsed as JSON: `src/nightshift/agent/checker.py:65` |
| 1.3.3 | 2 | Sanitise data for risky contexts, limit its length | met | `src/nightshift/agent/postmortem.py:79`; `src/nightshift/agent/prompts.py:25` |
| 1.3.4 | 2 | Sanitise SVG uploads | not applicable | No uploads |
| 1.3.5 | 2 | Sanitise user-supplied templates or expressions | not applicable | None accepted |
| 1.3.6 | 2 | Prevent server-side request forgery | met | The only target is `OLLAMA_URL` from configuration: `tests/test_config.py::test_ollama_url_must_be_plain_http`; no redirects: `src/nightshift/agent/llm.py:209` |
| 1.3.7 | 2 | No templates built from input | not applicable | No template engine |
| 1.3.8 | 2 | No JNDI injection | not applicable | No JNDI |
| 1.3.9 | 2 | No memcache injection | not applicable | No memcache |
| 1.3.10 | 2 | Sanitise format strings | met | Input goes into `extra` fields or fixed messages, never into a format string; checked by grep of logging calls in `src/` |
| 1.3.11 | 2 | No mail injection | not applicable | No mail |
| 1.4.1 | 2 | Memory-safe operations | not applicable | Python only |
| 1.4.2 | 2 | Prevent integer overflow | not applicable | Python integers; ranges are checked anyway: `tests/security/adversarial/test_http.py::test_malformed_and_confused_bodies_are_refused` |
| 1.4.3 | 2 | Release memory safely | not applicable | Python only |
| 1.5.1 | 1 | Restrictive XML parsing | not applicable | No XML |
| 1.5.2 | 2 | Safe deserialisation | met | JSON into typed models only; no pickle or YAML in `src/` |

## V2 Validation and business logic

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 2.1.1 | 1 | Document validation rules | met | `SPEC.md` section 10 and the committed `docs/api/openapi.json`; `tests/api/test_openapi.py::test_committed_document_is_current` |
| 2.1.2 | 2 | Document checks across related fields | met | `SPEC.md` fix and flag rules; `src/nightshift/agent/checker.py:119` |
| 2.1.3 | 2 | Document business limits per user and overall | met | `SPEC.md:495`; `src/nightshift/config.py:119` |
| 2.2.1 | 1 | Validate input against expected values and ranges | met | `tests/api/test_validation.py::test_c12_strict_bodies`; two loose patterns are QA-16 and QA-25 |
| 2.2.2 | 1 | Validate on the server | met | `tests/api/test_validation.py::test_c12_strict_bodies` |
| 2.2.3 | 2 | Check that related fields fit together | met | `src/nightshift/agent/checker.py:108`; `tests/security/adversarial/test_agent_safety.py::test_unlisted_or_altered_fixes_never_reach_approval` |
| 2.3.1 | 1 | Run flows in the right order only | met | `tests/api/test_approval.py::test_wrong_state_and_double_approval` |
| 2.3.2 | 2 | Enforce the documented business limits | met | `tests/security/adversarial/test_http.py::test_parallel_guesses_do_not_get_past_the_lock`, `::test_refused_requests_do_not_spend_the_investigation_budget` |
| 2.3.3 | 2 | Complete an operation fully or roll it back | met | `tests/security/adversarial/test_approval_and_audit.py::test_shutdown_during_a_fix_reports_the_fix` |
| 2.3.4 | 2 | Lock limited resources against double use | met | `tests/security/adversarial/test_approval_and_audit.py::test_racing_decisions_run_the_fix_once` |
| 2.4.1 | 2 | Limit excessive automated calls | met | `tests/security/adversarial/test_http.py::test_a_viewer_cannot_grow_the_audit_log_without_limit`, `::test_ipv6_addresses_of_one_network_share_a_limit` |

## V3 Web frontend

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 3.2.1 | 1 | Stop responses being shown in the wrong context | met | `src/nightshift/security/middleware.py:44`; `tests/security/test_headers.py::test_c15_json_gets_api_csp_and_no_store` |
| 3.2.2 | 1 | Show text as text | met | Angular templates escape all text; no `innerHTML` or `bypassSecurityTrust` in `web/src/app` (searched 23 Dec 2026) |
| 3.3.1 | 1 | Secure cookies with a protected name prefix | met | `tests/security/test_login.py::test_c05_login_sets_hardened_cookie_and_returns_session`; the plain name is for development only |
| 3.3.2 | 2 | SameSite set to fit each cookie | met | `src/nightshift/security/routes.py:57` |
| 3.3.3 | 2 | `__Host-` prefix | met | `tests/security/test_login.py::test_c05_login_sets_hardened_cookie_and_returns_session` |
| 3.3.4 | 2 | HttpOnly session cookie | met | `src/nightshift/security/routes.py:56` |
| 3.4.1 | 1 | HSTS for a year or more, with subdomains at Level 2 | accepted risk | R-09: right value, off by default, on with `NIGHTSHIFT_HSTS=true` behind TLS: `src/nightshift/security/middleware.py:49`; `tests/security/test_headers.py::test_c15_hsts_only_when_enabled` |
| 3.4.2 | 1 | CORS origins fixed or allow-listed | met | `tests/api/test_openapi.py::test_c13_cors_for_exact_origins_only` |
| 3.4.3 | 2 | CSP with object-src and base-uri set to none | accepted risk | R-12: object-src is 'none'; base-uri is 'none' for the API and 'self' for pages |
| 3.4.4 | 2 | nosniff on every response | met | `src/nightshift/security/middleware.py:137` |
| 3.4.5 | 2 | Referrer policy | met | `src/nightshift/security/middleware.py:138` |
| 3.4.6 | 2 | frame-ancestors on every response | met | `src/nightshift/security/middleware.py:44` |
| 3.5.1 | 1 | CSRF protection | met | `tests/security/test_csrf.py::test_c07_wrong_token_is_403`; `tests/security/adversarial/test_http.py::test_foreign_origins_are_refused` |
| 3.5.2 | 1 | If CORS preflight is the defence, it cannot be skipped | not applicable | A token is the defence (3.5.1) |
| 3.5.3 | 1 | Changes never use GET | met | Every changing route is a POST: `src/nightshift/api/routes.py:234`; `tests/security/test_authz_matrix.py::test_t30_every_route_is_in_the_table` |
| 3.5.4 | 2 | Separate applications on separate hosts | met | One application per origin; hosts are allow-listed: `tests/security/adversarial/test_http.py::test_foreign_hosts_are_refused` |
| 3.5.5 | 2 | Check postMessage senders | met | The app has no `message` listener and never calls `postMessage` (searched 23 Dec 2026) |
| 3.7.1 | 2 | Supported client technology only | met | HTML, CSS and JavaScript only; no plug-ins, and `object-src 'none'`: `src/nightshift/security/middleware.py:44` |
| 3.7.2 | 2 | Redirect to allow-listed places only | met | No redirect uses input; a socket test of `//evil.example/` gave 404 without a Location header |

## V4 API and web service

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 4.1.1 | 1 | Correct Content-Type | met | `src/nightshift/security/errors.py:135`; seen on every response of the socket test |
| 4.1.2 | 2 | Redirect to HTTPS only for people, not for API calls | not applicable | The app itself never redirects to HTTPS (R-09) |
| 4.1.3 | 2 | Users cannot override headers set by a proxy | met | `tests/security/adversarial/test_http.py::test_a_second_forwarded_header_cannot_choose_the_client_ip` |
| 4.2.1 | 2 | Clear message boundaries, no request smuggling | met | `tests/security/adversarial/test_http.py::test_two_body_lengths_are_refused` |
| 4.3.1 | 2 | Limit GraphQL cost | not applicable | No GraphQL |
| 4.3.2 | 2 | GraphQL introspection off | not applicable | No GraphQL |
| 4.4.1 | 1 | WebSocket over TLS | not applicable | No WebSocket; events use SSE |
| 4.4.2 | 2 | WebSocket Origin check | not applicable | No WebSocket |
| 4.4.3 | 2 | WebSocket session tokens | not applicable | No WebSocket |
| 4.4.4 | 2 | WebSocket token issue | not applicable | No WebSocket |

## V5 File handling

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 5.1.1 | 2 | Document upload rules | not applicable | No uploads |
| 5.2.1 | 1 | Accept only file sizes the app can handle | not applicable | No uploads; bodies stop at 16 KiB: `tests/api/test_validation.py::test_c12_json_only_and_body_limit` |
| 5.2.2 | 1 | Check file type and content | not applicable | No uploads |
| 5.2.3 | 2 | Check archives before unpacking | not applicable | No uploads |
| 5.3.1 | 1 | Uploaded files are never executed | not applicable | No uploads |
| 5.3.2 | 1 | Safe file paths | met | `tests/api/test_web.py::test_t11_no_path_traversal`; 26 hostile paths over a socket, none left the folder |
| 5.4.1 | 2 | Ignore or check user file names in downloads | not applicable | No downloads |
| 5.4.2 | 2 | Encode file names in responses | not applicable | No downloads |
| 5.4.3 | 2 | Scan untrusted files | not applicable | No uploads |

## V6 Authentication

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 6.1.1 | 1 | Document login throttling and how it avoids locking people out | met | C-02 and R-10 in the threat model |
| 6.1.2 | 2 | Keep a list of words not allowed in passwords | met | `COMMON_WORDS` in `src/nightshift/security/passwords.py` |
| 6.1.3 | 2 | Document every way to sign in | met | Threat model C-02 (people) and C-09 (MCP keys) |
| 6.2.1 | 1 | At least 8 characters | met | `src/nightshift/security/passwords.py:27` |
| 6.2.2 | 1 | People can change their password | met | `POST /auth/password`: `tests/security/test_password_change.py::test_change_ends_every_other_session` |
| 6.2.3 | 1 | A change needs the old and the new password | met | `tests/security/test_password_change.py::test_refused_changes` |
| 6.2.4 | 1 | Refuse common passwords | accepted risk | R-13: rules with a word list, not a list of the most common passwords; `tests/security/test_passwords.py::test_easy_passwords_are_refused` |
| 6.2.5 | 1 | No composition rules | met | `src/nightshift/security/passwords.py:39` |
| 6.2.6 | 1 | Password field is masked | met | `web/src/app/features/auth/password.page.ts:123`; a Show button reveals one field at a time |
| 6.2.7 | 1 | Paste and password managers work | met | `autocomplete` names each field and nothing blocks pasting: `web/src/app/features/auth/password.page.ts:125` |
| 6.2.8 | 1 | Check the password exactly as typed | met | `src/nightshift/security/passwords.py:112` |
| 6.2.9 | 2 | Allow 64 characters or more | met | `src/nightshift/security/passwords.py:28` |
| 6.2.10 | 2 | No forced rotation | met | No expiry field: `src/nightshift/security/users.py:43` |
| 6.2.11 | 2 | Refuse passwords with listed words | met | `tests/security/test_passwords.py::test_easy_passwords_are_refused` |
| 6.2.12 | 2 | Refuse breached passwords | accepted risk | R-13 |
| 6.3.1 | 1 | Stop credential stuffing and guessing | met | `tests/security/test_login.py`; `tests/security/adversarial/test_http.py::test_guesses_from_many_networks_are_bounded` |
| 6.3.2 | 1 | No default accounts | met | `tests/security/test_context.py::test_c03_no_users_by_default` |
| 6.3.3 | 2 | Multi-factor sign-in | accepted risk | R-11 |
| 6.3.4 | 2 | No undocumented way to sign in | met | Only the login route and MCP keys: `src/nightshift/security/routes.py:64`, `src/nightshift/security/middleware.py:317` |
| 6.4.1 | 1 | Initial passwords expire or are single use | met | A password set by an administrator only allows choosing a new one: `tests/security/test_password_change.py::test_a_temporary_password_only_allows_changing_it` |
| 6.4.2 | 1 | No hints or secret questions | met | None in `src/nightshift/security/users.py:43` |
| 6.4.3 | 2 | Safe reset of a forgotten password | met | Administrator CLI only: `tests/security/test_cli.py::test_c01_users_list_disable_set_password` |
| 6.4.4 | 2 | Identity check when a factor is lost | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.5.1 | 2 | One-time codes work once | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.5.2 | 2 | Hash short lookup secrets | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.5.3 | 2 | Random seeds for codes | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.5.4 | 2 | Enough entropy in codes | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.5.5 | 2 | Short code lifetime | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.6.1 | 2 | Limits on phone codes | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.6.2 | 2 | Codes bound to their request | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.6.3 | 2 | Code guessing limited | not applicable | No one-time codes, lookup secrets or second factor exist (see 6.3.3) |
| 6.8.1 | 2 | Users kept apart per identity provider | not applicable | No identity provider or federation |
| 6.8.2 | 2 | Check assertion signatures | not applicable | No identity provider or federation |
| 6.8.3 | 2 | Assertions used once | not applicable | No identity provider or federation |
| 6.8.4 | 2 | Check sign-in strength at the provider | not applicable | No identity provider or federation |

## V7 Session management

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 7.1.1 | 2 | Document session timeouts | met | `SPEC.md:691` |
| 7.1.2 | 2 | Document the number of parallel sessions | met | [Data and keys](data-and-keys.md), section Sessions |
| 7.1.3 | 2 | Document federated sessions | not applicable | No identity provider or federation |
| 7.2.1 | 1 | Check sessions on the server | met | `src/nightshift/security/sessions.py:93` |
| 7.2.2 | 1 | Dynamic tokens, not static keys | met | `tests/security/test_sessions.py::test_c05_ids_are_random_and_only_hashes_are_kept` |
| 7.2.3 | 1 | Random tokens of at least 128 bits | met | `tests/security/test_sessions.py::test_c05_ids_are_random_and_only_hashes_are_kept` |
| 7.2.4 | 1 | New token at sign-in, old one ended | met | `tests/security/test_login.py::test_c05_new_session_at_every_login_and_old_one_ends`; `tests/security/adversarial/test_http.py::test_a_planted_session_id_is_never_adopted` |
| 7.3.1 | 2 | Idle timeout | met | `tests/security/test_sessions.py::test_c05_idle_expiry` |
| 7.3.2 | 2 | Absolute timeout | met | `tests/security/test_sessions.py::test_c05_absolute_expiry_even_when_active` |
| 7.4.1 | 1 | An ended session is unusable | met | `tests/security/adversarial/test_http.py::test_stream_ends_with_the_session` |
| 7.4.2 | 1 | Disabling an account ends its sessions | met | `tests/security/adversarial/test_http.py::test_stream_ends_with_the_session` |
| 7.4.3 | 2 | Offer to end other sessions after a password change | met | A new password ends them all: `src/nightshift/security/users.py:52` |
| 7.4.4 | 2 | Sign-out visible everywhere | met | Sign out is in the header of every page, in the menu on phones: `web/src/app/shell/header.ts`; `web/e2e/real.spec.ts` |
| 7.4.5 | 2 | Administrators can end sessions | met | `users set-password` or `users disable` on the command line ends a user's sessions: `tests/security/test_deps.py` |
| 7.5.1 | 2 | Sign in again before changing account data | not applicable | The app has no account changes |
| 7.5.2 | 2 | People can see and end their sessions | accepted risk | R-15: a person ends all other sessions by changing the password, but cannot list them |
| 7.6.1 | 2 | Federated session lifetime | not applicable | No identity provider or federation |
| 7.6.2 | 2 | No session without a user action | met | Sessions are made at login only: `src/nightshift/security/routes.py:94` |

## V8 Authorization

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 8.1.1 | 1 | Document who may do what | met | `SPEC.md:479` and the rows around it; R-06 |
| 8.1.2 | 2 | Document field-level access | met | Threat model C-21: hidden scenario fields |
| 8.2.1 | 1 | Function-level access control | met | `src/nightshift/security/deps.py:88`; `tests/api/test_approval.py::test_t30_approve_needs_approver_role` |
| 8.2.2 | 1 | Object-level access control | accepted risk | R-06: incidents are shared by the team by design |
| 8.2.3 | 2 | Field-level access control | met | `src/nightshift/api/routes.py:219`; extra input fields are refused: `tests/api/test_approval.py::test_t05_body_cannot_name_the_approver` |
| 8.3.1 | 1 | Access decided on the server | met | `src/nightshift/security/deps.py:88` |
| 8.4.1 | 2 | Tenant separation | not applicable | One team per deployment |

## V9 Self-contained tokens

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 9.1.1 | 1 | Check token signatures | not applicable | No self-contained tokens; sessions and MCP keys are looked up |
| 9.1.2 | 1 | Allow-listed algorithms | not applicable | No self-contained tokens |
| 9.1.3 | 1 | Trusted key sources | not applicable | No self-contained tokens |
| 9.2.1 | 1 | Check token validity times | not applicable | No self-contained tokens |
| 9.2.2 | 2 | Check token type | not applicable | No self-contained tokens |
| 9.2.3 | 2 | Check token audience | not applicable | No self-contained tokens |
| 9.2.4 | 2 | Audience limits per key | not applicable | No self-contained tokens |

## V10 OAuth and OIDC

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 10.1.1 | 2 | Tokens only where needed | not applicable | No OAuth or OpenID Connect |
| 10.1.2 | 2 | Bind responses to the same browser and request | not applicable | No OAuth or OpenID Connect |
| 10.2.1 | 2 | CSRF protection of the code flow | not applicable | No OAuth or OpenID Connect |
| 10.2.2 | 2 | Mix-up defence | not applicable | No OAuth or OpenID Connect |
| 10.3.1 | 2 | Check access token audience | not applicable | No OAuth or OpenID Connect |
| 10.3.2 | 2 | Authorise by token claims | not applicable | No OAuth or OpenID Connect |
| 10.3.3 | 2 | Identify users by issuer and subject | not applicable | No OAuth or OpenID Connect |
| 10.3.4 | 2 | Check sign-in strength claims | not applicable | No OAuth or OpenID Connect |
| 10.4.1 | 1 | Exact redirect URIs | not applicable | No OAuth or OpenID Connect |
| 10.4.2 | 1 | Codes used once | not applicable | No OAuth or OpenID Connect |
| 10.4.3 | 1 | Short-lived codes | not applicable | No OAuth or OpenID Connect |
| 10.4.4 | 1 | Only needed grants | not applicable | No OAuth or OpenID Connect |
| 10.4.5 | 1 | Refresh token replay defence | not applicable | No OAuth or OpenID Connect |
| 10.4.6 | 2 | PKCE required | not applicable | No OAuth or OpenID Connect |
| 10.4.7 | 2 | Safe client registration | not applicable | No OAuth or OpenID Connect |
| 10.4.8 | 2 | Refresh tokens expire | not applicable | No OAuth or OpenID Connect |
| 10.4.9 | 2 | Users can revoke tokens | not applicable | No OAuth or OpenID Connect |
| 10.4.10 | 2 | Confidential clients authenticate | not applicable | No OAuth or OpenID Connect |
| 10.4.11 | 2 | Only needed scopes | not applicable | No OAuth or OpenID Connect |
| 10.5.1 | 2 | Nonce check | not applicable | No OAuth or OpenID Connect |
| 10.5.2 | 2 | Stable user identifier | not applicable | No OAuth or OpenID Connect |
| 10.5.3 | 2 | Exact issuer | not applicable | No OAuth or OpenID Connect |
| 10.5.4 | 2 | ID token audience | not applicable | No OAuth or OpenID Connect |
| 10.5.5 | 2 | Safe back-channel logout | not applicable | No OAuth or OpenID Connect |
| 10.6.1 | 2 | Allowed response modes | not applicable | No OAuth or OpenID Connect |
| 10.6.2 | 2 | No forced logout | not applicable | No OAuth or OpenID Connect |
| 10.7.1 | 2 | Consent per request | not applicable | No OAuth or OpenID Connect |
| 10.7.2 | 2 | Clear consent screen | not applicable | No OAuth or OpenID Connect |
| 10.7.3 | 2 | Consent can be reviewed and revoked | not applicable | No OAuth or OpenID Connect |

## V11 Cryptography

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 11.1.1 | 2 | Written key management policy | met | [Data and keys](data-and-keys.md), section Keys and algorithms |
| 11.1.2 | 2 | Inventory of keys and algorithms | met | [Data and keys](data-and-keys.md), section Keys and algorithms |
| 11.2.1 | 2 | Proven cryptographic libraries | met | Standard library only: `src/nightshift/security/passwords.py:51`, `src/nightshift/security/audit.py:50` |
| 11.2.2 | 2 | Algorithms can be replaced | met | The cost is stored with each hash: `src/nightshift/security/passwords.py:71`; old hashes are not upgraded at sign-in |
| 11.2.3 | 2 | At least 128 bits of security | met | SHA-256, 256-bit session IDs: `src/nightshift/security/audit.py:50` |
| 11.3.1 | 1 | No weak cipher modes | not applicable | Nothing is encrypted by the app |
| 11.3.2 | 1 | Approved ciphers | not applicable | Nothing is encrypted by the app |
| 11.3.3 | 2 | Authenticated encryption | not applicable | Nothing is encrypted by the app |
| 11.4.1 | 1 | Approved hash functions | met | `src/nightshift/security/audit.py:50` |
| 11.4.2 | 2 | Strong password hashing at current cost | met | scrypt N=2^15, r=8, p=3: `tests/security/adversarial/test_primitives.py::test_scrypt_cost_meets_the_asvs_table` |
| 11.4.3 | 2 | Integrity hashes of 256 bits | met | `src/nightshift/security/audit.py:50` |
| 11.4.4 | 2 | Stretched keys from passwords | not applicable | No key is derived from a password |
| 11.5.1 | 2 | Random values from a secure generator, 128 bits or more | met | `src/nightshift/security/sessions.py:71`; `src/nightshift/security/keys.py:138` |
| 11.6.1 | 2 | Approved key generation and signatures | not applicable | No key pairs or signatures |

## V12 Secure communication

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 12.1.1 | 1 | Current TLS versions only | accepted risk | R-09 in the threat model: TLS is the reverse proxy's job; nothing in this repository configures or tests one |
| 12.1.2 | 2 | Recommended cipher suites | accepted risk | R-09 in the threat model: TLS is the reverse proxy's job; nothing in this repository configures or tests one |
| 12.1.3 | 2 | Check client certificates | not applicable | No client certificates |
| 12.2.1 | 1 | TLS for all external HTTP | accepted risk | R-09 in the threat model: TLS is the reverse proxy's job; nothing in this repository configures or tests one |
| 12.2.2 | 1 | Publicly trusted certificates | accepted risk | R-09 in the threat model: TLS is the reverse proxy's job; nothing in this repository configures or tests one |
| 12.3.1 | 2 | Encrypt every connection | accepted risk | R-08: Ollama has no TLS or login and must stay on localhost or a private network |
| 12.3.2 | 2 | Check server certificates | not applicable | The only outbound call is plain HTTP to Ollama (12.3.1) |
| 12.3.3 | 2 | TLS between internal services | accepted risk | R-08: Ollama has no TLS or login and must stay on localhost or a private network |
| 12.3.4 | 2 | Trusted internal certificates | accepted risk | R-08: Ollama has no TLS or login and must stay on localhost or a private network |

## V13 Configuration

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 13.1.1 | 2 | Document all communication | met | Trust boundaries and data flows in the threat model |
| 13.2.1 | 2 | Authenticate calls between components | accepted risk | R-08: Ollama has no TLS or login and must stay on localhost or a private network |
| 13.2.2 | 2 | Least-privilege service accounts | met | The container runs as user 10001 without capabilities, on a read-only file system, and can write only to its data folder: `Dockerfile`, `compose.yaml`; checked by the container job in `security.yml` (passed on `aa6cc97`) |
| 13.2.3 | 2 | No default service credentials | met | `tests/security/test_context.py::test_c03_no_users_by_default` |
| 13.2.4 | 2 | Allow-list of outside systems | met | One configured address: `src/nightshift/config.py:67` |
| 13.2.5 | 2 | Server may contact or load from listed places only | met | As 13.2.4; files come from fixed folders: `tests/api/test_web.py::test_t11_no_path_traversal` |
| 13.3.1 | 2 | Manage secrets outside code and builds | met | Only hashes are stored: `tests/security/test_users.py::test_c01_add_persists_only_the_hash`; secret scan: `.github/workflows/security.yml:54` |
| 13.3.2 | 2 | Least-privilege access to secrets | met | The data folder belongs to that user with mode 0700 (`Dockerfile`), and the files are made with mode 0600 (`src/nightshift/security/_fileio.py:103`, `audit.py:171`). They hold hashes, never passwords or keys |
| 13.4.1 | 1 | No source control metadata served | met | Hidden files are refused: `tests/api/test_web.py::test_safe_relative` |
| 13.4.2 | 2 | Debug off in production | met | `tests/test_config.py::test_production_refuses_unsafe_options` |
| 13.4.3 | 2 | No directory listings | met | `/sub/` over a socket gave the app page, no listing; `src/nightshift/api/web.py:69` |
| 13.4.4 | 2 | TRACE off | met | TRACE on `/api/v1/state` gave 405 in this review |
| 13.4.5 | 2 | No accidental API docs or monitoring | met | `tests/api/test_openapi.py::test_t22_hidden_by_default`; `/health` and `/ready` are public on purpose |

## V14 Data protection

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 14.1.1 | 2 | Classify sensitive data | met | [Data and keys](data-and-keys.md), first table |
| 14.1.2 | 2 | Document protection per level | met | [Data and keys](data-and-keys.md), first table |
| 14.2.1 | 1 | No sensitive data in URLs | met | Tokens travel in a cookie, a header or the body; an MCP key in the query gave 401 |
| 14.2.2 | 2 | Sensitive data not cached on the way | met | `src/nightshift/security/middleware.py:144` |
| 14.2.3 | 2 | No sensitive data to third parties | met | Local model only; no trackers in the server |
| 14.2.4 | 2 | Controls per data level | met | [Data and keys](data-and-keys.md): each level names its controls and which are built in |
| 14.3.1 | 1 | Browser data cleared at sign-out | met | Data lives in the memory of the pages, which close at sign-out; answers are `no-store`: `src/nightshift/security/middleware.py:160` |
| 14.3.2 | 2 | Anti-caching headers | met | `tests/security/test_headers.py::test_c15_json_gets_api_csp_and_no_store` |
| 14.3.3 | 2 | No sensitive data in browser storage | met | Only the light or dark choice is stored: `web/src/app/core/theme.service.ts:34` |

## V15 Secure coding and architecture

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 15.1.1 | 1 | Document time limits for updating components | met | [Data and keys](data-and-keys.md), section Updating dependencies |
| 15.1.2 | 2 | Inventory of components | met | `.github/workflows/security.yml:68`; hashed lock files in `requirements/` |
| 15.1.3 | 2 | Document expensive functions | met | Budgets in `src/nightshift/config.py:80` and `SPEC.md`; the scanner cost was not known (QA-01) |
| 15.2.1 | 1 | No component past its update limit | met | No known vulnerability in either lockfile: [scan-results.md](scan-results.md) |
| 15.2.2 | 2 | Defend against expensive functions | met | `tests/security/adversarial/test_agent_safety.py::test_scanner_is_fast_on_short_hostile_text`; `tests/security/adversarial/test_http.py::test_a_body_that_never_finishes_is_given_up` |
| 15.2.3 | 2 | No test or sample code in production | met | `tests/security/test_context.py::test_c03_dev_users_refused_in_production` |
| 15.3.1 | 1 | Return only needed fields | met | `src/nightshift/api/routes.py:219` |
| 15.3.2 | 2 | Outbound calls do not follow redirects | met | `src/nightshift/agent/llm.py:209` |
| 15.3.3 | 2 | No mass assignment | met | `tests/api/test_validation.py::test_c12_strict_bodies` |
| 15.3.4 | 2 | Take the client IP from a trusted field | met | `tests/security/adversarial/test_http.py::test_a_second_forwarded_header_cannot_choose_the_client_ip` |
| 15.3.5 | 2 | Strict types | met | `tests/security/adversarial/test_http.py::test_malformed_and_confused_bodies_are_refused` |
| 15.3.6 | 2 | No prototype pollution | met | Server data is read as typed JSON and never merged by key into shared objects (searched 23 Dec 2026) |
| 15.3.7 | 2 | No parameter pollution | met | Repeated headers are read as one list; one parser reads each JSON body, so nothing can disagree about duplicate keys |

## V16 Logging and error handling

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 16.1.1 | 2 | Log inventory with retention | met | [Data and keys](data-and-keys.md), section Logs |
| 16.2.1 | 2 | Who, what, when and where in each entry | met | `tests/security/test_audit.py::test_c10_entry_fields_and_request_id_default` |
| 16.2.2 | 2 | UTC timestamps | met | `src/nightshift/security/audit.py:131` |
| 16.2.3 | 2 | Logs go to documented places only | met | [Data and keys](data-and-keys.md), section Logs |
| 16.2.4 | 2 | Machine-readable logs | met | `src/nightshift/security/logging.py:89` |
| 16.2.5 | 2 | Secrets kept out of logs | met | `tests/security/test_audit.py::test_c10_details_never_hold_secrets`; the session cookie was not in the server log of the socket test |
| 16.3.1 | 2 | Log every sign-in attempt | met | `src/nightshift/security/routes.py:83` |
| 16.3.2 | 2 | Log refused access | met | `src/nightshift/security/deps.py:99` |
| 16.3.3 | 2 | Log attempts to get past controls | met | `src/nightshift/security/deps.py:138` |
| 16.3.4 | 2 | Log unexpected errors | met | `src/nightshift/security/middleware.py:154` |
| 16.4.1 | 2 | No log injection | met | `src/nightshift/security/logging.py:110`; an encoded line break in a URL stayed on one line |
| 16.4.2 | 2 | Logs protected from change | accepted risk | R-03: edits are detected, a rewrite is not |
| 16.4.3 | 2 | Logs copied to a separate system | accepted risk | R-03: left to the operator |
| 16.5.1 | 2 | Generic errors | met | `tests/security/adversarial/test_http.py::test_hostile_ids_never_reach_an_incident` |
| 16.5.2 | 2 | Keep working safely when a dependency fails | met | `tests/api/test_ready.py::test_degraded_when_model_unavailable` |
| 16.5.3 | 2 | Fail closed | met | `tests/security/adversarial/test_approval_and_audit.py::test_damaged_audit_log_blocks_approval` |

## V17 WebRTC

| No. | Level | Requirement in short | Status | Evidence or reason |
| --- | --- | --- | --- | --- |
| 17.1.1 | 2 | TURN address limits | not applicable | No WebRTC |
| 17.2.1 | 2 | DTLS key protection | not applicable | No WebRTC |
| 17.2.2 | 2 | DTLS cipher suites | not applicable | No WebRTC |
| 17.2.3 | 2 | SRTP authentication | not applicable | No WebRTC |
| 17.2.4 | 2 | Malformed SRTP | not applicable | No WebRTC |
| 17.3.1 | 2 | Signalling floods | not applicable | No WebRTC |
| 17.3.2 | 2 | Malformed signalling | not applicable | No WebRTC |
