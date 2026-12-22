# Security policy

## Supported versions

Only the latest release on the `main` branch gets security fixes.

## Reporting a vulnerability

Please report security problems privately through GitHub's private vulnerability reporting on this
repository ("Security" tab, "Report a vulnerability"). Do not open a public issue. Include what you
found, how to reproduce it, and the impact you expect. You will get an answer within 7 days, and a fix
or a written risk decision within 30 days for confirmed issues.

## Security design in brief

Nightshift was reviewed against OWASP ASVS 5.0 Levels 1 and 2. It does not meet every requirement; the
checklist lists the open points and the accepted risks. The details, with threat and control IDs, are in
[`docs/security/threat-model.md`](docs/security/threat-model.md), the requirement-by-requirement
checklist in [`docs/security/asvs-checklist.md`](docs/security/asvs-checklist.md), and the
mapping to the OWASP Top 10 lists in [`docs/security/owasp-mapping.md`](docs/security/owasp-mapping.md).

- **The model can only read.** The agent reaches the simulated shop through nine read-only MCP tools.
  It has no write tools and no network, file or shell access.
- **People approve every change.** A fix is a proposal from an allow-list. Only a signed-in approver
  can run it, and the approval is bound to a hash of the exact proposal. Every decision is written to
  a hash-chained audit log before anything runs.
- **Telemetry is untrusted.** Log lines, traces, change notes and runbooks can carry instructions
  aimed at the model. They are passed as delimited, escaped data, flagged when they look like
  injection, and can never trigger an action on their own.
- **Standard web controls.** Server-side sessions in HttpOnly, SameSite=Strict, Secure cookies; CSRF
  tokens; role checks on every route; strict input validation; rate limits; a strict Content
  Security Policy; generic errors with request IDs; structured logs with secrets redacted.

## Running it safely

- Keep `NIGHTSHIFT_ENV=production` (the default) anywhere other than your own machine. Production
  refuses development users, debug output, insecure cookies and wildcard CORS.
- Put a reverse proxy with TLS in front, set `NIGHTSHIFT_HSTS=true` and `NIGHTSHIFT_ALLOWED_HOSTS`
  to your host name, and keep the Ollama port private.
- Create users with `python -m nightshift.security users add <name> --role <role>`; there are no
  default accounts. Store the users file, MCP keys file and audit log outside the repository with
  access for the service account only.
- Check the audit log with `python -m nightshift.security audit verify`, and copy it to separate
  storage if you need evidence that survives a compromised host.

See [`docs/operations/runbook.md`](docs/operations/runbook.md) for deployment and operations.
