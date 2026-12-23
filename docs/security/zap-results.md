# OWASP ZAP baseline

Last run on 23 December 2026 with ZAP 2.17.1 through `scripts/security/zap.ps1`, against a Nightshift
started by that script on 127.0.0.1: development mode, no users, no model, and a build of the web app from the
same day, at the commit named "Add measured results, real replays, the README and the readiness review".

**Result: 0 high, 0 medium, 0 low and 2 informational alert types. Neither needs a change.**

| Alert | Risk (confidence) | Where | Assessment |
| --- | --- | --- | --- |
| Modern Web Application (10109) | Informational (medium) | `GET /`, 2 times | True and harmless: the page is drawn by JavaScript. ZAP suggests its browser-based crawler for such pages; see the limits below |
| Authentication Request Identified (10111) | Informational (high) | `POST /api/v1/auth/login` | True and harmless: ZAP recognised the sign-in request. It is a hint for setting up signed-in scans, not a weakness |

Both are set to IGNORE, with a reason, in `.github/zap-baseline.conf`, so the CI job fails on anything else.

## What ran

- ZAP requested the 19 operations of `docs/api/openapi.json`, then crawled from `/` (34 addresses in the first
  of three runs on that day; all gave the same alerts). It reads the answers with its passive rules: headers,
  cookies, caching, leaks in text, known-vulnerable scripts. The packaged baseline scan works the same way.
- The API answered 401 on every route that needs a session, 422 to the invalid sign-in, and 404 elsewhere.

## Limits

- **Not signed in.** The answers behind the sign-in were not seen, nor the session cookie. The Python tests check
  roles, cookies, CSRF and headers.
- **No attacks.** A baseline sends no attack payloads.
- **No browser crawl**, so only the scripts named in `index.html` were fetched, not the pages loaded later.
- ZAP logged that it could not resolve the schema references in the OpenAPI file. The request bodies it sent may
  be poor examples; the routes themselves were all requested.
- The container was not scanned here, because Docker is not available on this machine. The container job in
  `.github/workflows/security.yml` is written to do that, in production mode; it has not run yet.
