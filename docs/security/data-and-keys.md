# Data, keys and update rules

The rules for running Nightshift. The shop is simulated and holds no real customer data, so this covers
what the service itself stores. "Built in" means the code or `compose.yaml` does it; the rest is up to
whoever runs it.

## Data and how it is protected

| Level | What | Where | Protection | Kept for |
| --- | --- | --- | --- | --- |
| Secret | Passwords, session IDs, MCP keys | Never stored in readable form: password and key hashes in files, session ID hashes in memory | Built in: hashed, left out of logs, files made with mode 0600 (on Linux), folder with mode 0700 in the container | Hashes: until the user or key is removed. Sessions: 30 minutes idle, 12 hours at most |
| Restricted | Usernames, roles, IP addresses, who approved what | Users file, audit log | Built in: only approvers read the audit log; every entry is chained to the one before. To do: copies on another machine | Audit log: 12 months, then delete the archived file |
| Internal | Incidents, tool results, model text, postmortems | Memory | Built in: sign-in needed, marked `no-store`, gone after a restart | The newest 200 incidents, until a restart |
| Public | Recorded replays, scenarios, runbooks, the web app | Repository | None needed: synthetic data | With the repository |

Nothing is sent to a third party. The model runs on the same machine or a private network.

## Logs

| Log | Holds | Goes to | Who reads it | Kept for |
| --- | --- | --- | --- | --- |
| Application log | Start, stop, errors, one line per request with the request ID. No passwords, cookies, keys or CSRF tokens | Standard output, as JSON | The operator of the machine | `compose.yaml` keeps 5 files of 10 MB each |
| Audit log | Sign-ins, refusals, shop changes, investigations, approvals, fixes, user and key changes | One file, `NIGHTSHIFT_AUDIT_LOG` | Approvers in the app, the operator on the machine | 12 months |

Nightshift writes logs nowhere else. The browser app sends none.

## Keys and algorithms

| Used for | Algorithm | Made by | Replaced |
| --- | --- | --- | --- |
| Passwords | scrypt, N=2^15, r=8, p=3, 16-byte random salt | The user, or 18 random bytes from the system | By the user at any time; at once if it may have leaked |
| Session IDs and CSRF tokens | 32 random bytes from the system; SHA-256 of the session ID is stored | The server at each sign-in | At each sign-in and password change |
| MCP keys | 32 random bytes from the system; SHA-256 is stored | `keys add` | Every 12 months, when someone with access leaves, or at once if one may have leaked |
| Audit chain | SHA-256 over the previous hash and the entry | The server | Never; a new chain only after a break |
| Approval | SHA-256 of the proposed fix | The server | Each proposal |

There are no encryption keys and no signing keys. TLS belongs to the reverse proxy, which has its own
certificates. If SHA-256 or scrypt had to be replaced, users would need new passwords and clients new keys;
an old audit log would be archived, and the new one would start a new chain.

A key belongs to one client and is never shared, written into code, or sent by email. The steps for
making, replacing and revoking one are in the [operations runbook](../operations/runbook.md).

## Sessions

One person can have 20 sessions at once. The next sign-in ends the oldest. A password change, a role change
or `users disable` ends all of them.

## Updating dependencies

| Known problem in a dependency | Update within |
| --- | --- |
| Critical, or already being exploited | 7 days |
| High | 14 days |
| Medium or low | 30 days |
| None, regular updates | 90 days |

The Security workflow and Dependabot look every week. When an update is not possible in time, the reason and
an end date go into the accepted risks of the [threat model](threat-model.md).
