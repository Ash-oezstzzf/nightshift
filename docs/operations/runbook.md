# Operations runbook

How to run Nightshift as if it were a production service. It is a portfolio project with a simulated
shop, and nobody uses it in production.

**What was tested.** On 23 December 2026 every `admin` command here, the start and stop of the API, the checks
with `curl` and `cmp`, and the failure cases in section 6 (except a stuck investigation) were run on Windows
against a copy laid out like the container image. **Docker was not available there, so no `docker` command
on this page has been run.** CI builds, starts and stops the image on every push, but not through compose. No reverse proxy was tested either: its headers were sent by hand. Commands marked "not run" have not
been tried.

The admin command is written once, as `admin`. Read it as:

```sh
# With containers (not run):
docker compose exec nightshift python -m nightshift.security ...
# Without containers, from the repository root, with the variables below set:
python -m nightshift.security ...
```

## 1. Deploy

### With containers (not run)

```sh
cp .env.example .env                                   # the defaults are safe
docker compose build
docker compose --profile setup run --rm pull-model     # downloads the model once, several GB
docker compose run --rm --no-deps nightshift python -m nightshift.security users add <name> --role approver
docker compose up --detach
docker compose ps                                      # nightshift must become "healthy"
```

The service listens on 127.0.0.1:8000 of the host. Without a GPU an investigation is slow: raise
`NIGHTSHIFT_REQUEST_TIMEOUT_S` and `NIGHTSHIFT_MAX_WALL_S` in `.env`.

### Without containers

Python 3.14, Node 24 and Ollama are needed. Build the web app with `npm ci --ignore-scripts` and
`npx ng build` in `web/`. Then (tried on Windows only, with packages from a local cache):

```sh
python -m venv /opt/nightshift/venv
/opt/nightshift/venv/bin/python -m pip install --require-hashes --only-binary :all: -r requirements/runtime.txt
export PYTHONPATH=src
export NIGHTSHIFT_USERS_FILE=/var/lib/nightshift/users.json
export NIGHTSHIFT_MCP_KEYS_FILE=/var/lib/nightshift/mcp-keys.json
export NIGHTSHIFT_AUDIT_LOG=/var/lib/nightshift/audit.jsonl
/opt/nightshift/venv/bin/python -m nightshift.api
```

Run it as its own account, and let only that account read `/var/lib/nightshift`. Settings come from
environment variables only; `.env.example` lists them all. Unsafe production settings stop the start with
exit status 2 and a message that names the variable.

### Behind a reverse proxy

Anyone who is not on the same machine must come through a proxy with TLS. The proxy must:

- pass the `Host` header unchanged;
- set `X-Forwarded-Proto`, and add the client's address as the **last** entry of `X-Forwarded-For`;
- not buffer `text/event-stream` answers, and allow them to stay open with 15 seconds between messages;
- limit connections, request rates and the time for headers (the application has no header timeout, R-14);
- never publish the Ollama port.

Then set these three, and restart:

```sh
NIGHTSHIFT_ALLOWED_HOSTS=oncall.example.test,127.0.0.1
NIGHTSHIFT_HSTS=true
NIGHTSHIFT_TRUST_PROXY=true
```

- Without `NIGHTSHIFT_TRUST_PROXY` every client has the proxy's address: all share one sign-in limit, and
  sign-in works but every change is refused with `csrf_failed`, because the browser's origin is `https`.
- With it, but without a proxy in front, any client can choose the address that the audit log records.
- `NIGHTSHIFT_HSTS` covers subdomains for two years. Check that they all have TLS first.

### Check a deployment

```sh
curl -s http://127.0.0.1:8000/api/v1/health    # {"status":"ok"}
curl -s http://127.0.0.1:8000/api/v1/ready     # "ready", or "degraded" while the model is missing
admin audit verify                             # Audit chain intact: N entries.
```

An answer of 400 "Invalid Host header." means the name is missing from `NIGHTSHIFT_ALLOWED_HOSTS`.

### Update and go back

Back up the state (section 4), then `docker compose build --pull` and `docker compose up --detach` (not
run). A restart signs everyone out and forgets open incidents, so wait until no investigation or fix is
running. To go back, check out the earlier version and build again. A users file written by a newer version
may hold fields an older one refuses: restore the backup from before the update with it.

## 2. Users

```sh
admin users add <name> --role viewer|operator|approver
admin users list
admin users set-password <name>
admin users disable <name>
admin users enable <name>
admin users set-role <name> --role viewer|operator|approver
```

- A viewer reads. An operator also changes the shop and starts investigations. An approver also decides on
  fixes and reads the audit log. Give out the lowest role that works.
- The password is generated and printed once. Send it over a separate, private channel. It is temporary:
  the person must choose their own at the first sign-in, and can do nothing else before that.
- To set a chosen one, pass `--password-stdin` and one line on standard input, never an argument.
- Changes work without a restart. A new password, a new role or `disable` ends that person's sessions at
  their next request.
- After `enable` the old password works again. If it may be known to others, set a new one first.
- There is no command to delete a user, so that names in the audit log always belong to somebody. Disable them.

## 3. MCP keys and rotation

```sh
admin keys add <client-name>       # printed once
admin keys list
admin keys revoke <client-name>
```

Clients send `Authorization: Bearer <key>` to `/mcp/`. New keys and revocations work at once.

Rotation, without a gap:

1. `admin keys add <client-name>-2`
2. Give the client the new key and see that it works.
3. `admin keys revoke <client-name>`. The old key gets 401 from then on.

Keys do not expire. Rotate them on a fixed date, and whenever someone with access leaves. For a person who
leaves: `admin users disable <name>`, and rotate the keys they knew. Nothing else in Nightshift is secret.

## 4. Audit log and backup

Back up `users.json`, `mcp-keys.json` and `audit.jsonl`. The `.lock` files next to them are empty and not
needed. The backup holds password hashes and names, so protect it like the original.

```sh
docker compose cp nightshift:/var/lib/nightshift/audit.jsonl audit-new.jsonl     # not run
admin --audit-log audit-new.jsonl audit verify                                    # Audit chain intact: N entries.
```

A copy made at the moment of a write can end in half an entry, and `verify` then says BROKEN. Copy again.

`verify` finds changed, removed or reordered entries. It cannot find entries cut off the end, or a file that
was rewritten as a whole. For that, keep copies on another machine and compare: the older copy must be the
exact beginning of the newer one.

```sh
cmp -n "$(wc -c < audit-old.jsonl)" audit-old.jsonl audit-new.jsonl && echo unchanged
```

The log never rotates by itself. To archive it, stop the service, move `audit.jsonl` away, and start again: a
new chain begins at entry 0. Verify the archived file and store it with its SHA-256.

## 5. Monitor

| Watch | Alarm when | Meaning |
| --- | --- | --- |
| `GET /api/v1/health` | It does not answer 200 | The process is down or stuck |
| `GET /api/v1/ready` | It answers 503 | `audit_log` or `simulator` is in error; sign-in and all changes are refused |
| `GET /api/v1/ready` | `degraded` for more than a few minutes | The model is missing, so investigations are refused, or the runbooks are |
| Log, level ERROR | Any line | See `message`; `request_id` links it to the person's error message |
| Audit `auth.login_failed`, `rate_limited` | Many in a short time | Password guessing |
| Audit `authz.denied`, `csrf.failed`, `mcp.auth_failed` | Any that nobody can explain | Someone is trying doors |
| Audit `user.added`, `user.password_changed`, `key.added` | Any you did not make | Someone else uses the admin command |
| Disk space of the state folder | Little is left | A full disk stops every change |

Logs are JSON, one object per line, on standard output (`docker compose logs nightshift`, not run). They
hold no passwords, cookies or keys. The access log records query strings, so never put a secret in a URL.
The newest audit entries: `admin audit tail -n 50`.

## 6. Incidents in Nightshift itself

**A password or session may be stolen.** `admin users disable <name>`; this ends the sessions. Read what
the account did: `admin audit tail -n 10000`, and look for the name in `actor`. Every approved fix is in
`fix.approved` and `fix.executed`. Give the person a new password (`set-password`) and enable them again
(section 2).

**An MCP key leaked.** `admin keys revoke <client-name>`, then add a new one. The tools only read, so check what
was exposed, not what was changed.

**The start is refused: "the audit log chain is broken at entry N".** Treat it as tampering until you know better.

1. Leave the service stopped and copy the log somewhere safe.
2. Compare it with the last backup (section 4), and look at the entries around N.
3. When the cause is known: `admin audit new-chain --keep-broken`. This keeps the old file as
   `audit.jsonl.broken-<time>` and starts a new chain whose first entry names it.
4. Start the service.

**`/ready` answers 503 with `"audit_log":"error"`.** The log cannot be written or its last entry is damaged.
Sign-in and changes are refused; reading still works for people already signed in. Free disk space or
repair the permissions. If the last entry is damaged, follow the steps above.

**Nobody can sign in, and the log says "users file changed and is now unreadable".** Restore `users.json` from
the backup. It works at once, without a restart, but everyone must sign in again. The same goes for
`mcp-keys.json` and MCP clients.

**The model is missing.** `/ready` says `degraded` and a new investigation gets 503. Look at the Ollama
container, and at whether the model was pulled. Everything else keeps working.

**An investigation does not end.** It stops by itself at its time limit (`NIGHTSHIFT_MAX_WALL_S`). To stop it
now, restart the service: the incident ends with an error, and open event streams close.

**A step is flagged "possible injection".** Text in the shop's data reads like an instruction to the model. The
model cannot act on it. Read the flagged evidence before deciding on the fix, and reject if in doubt.

**A dependency has a known vulnerability.** The weekly Security workflow or Dependabot reports it. Update the
locks with `python scripts/lock.py --upgrade` (Python) or `npm update` in `web/` (both not run), run the
tests, build and deploy. If there is no fix, record the decision in the threat model.

## 7. Stop

`docker compose stop` (not run) or SIGTERM. A running investigation ends with a clear error, event streams
close, and the last audit entry is `system.shutdown`. The application takes at most about 10 seconds; the
compose file allows 20. If the last entry is something else, the process was killed.
