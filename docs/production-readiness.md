# Production-readiness review

Date: 23 December 2026, for version 0.1.0. This review treats Nightshift as if a client were about to use it. In
fact it is a portfolio project with a simulated shop, and nobody uses it in production.

**Verdict:** ready to run as a demo or for one small team on one machine, with a person approving every fix. Not
ready to act on a real shop, because it has no connection to real systems, by design.

| Area | State | Evidence or gap |
| --- | --- | --- |
| Function | Ready | Live and Replay work with the real model; browser tests against a mock and the real server |
| Diagnosis quality | Good enough only with a person deciding | Right root cause in 57% of held-out scenarios, right fix in 78%, false alarms in 4 of 8 healthy ones ([results](../evals/results/README.md)) |
| Safety of actions | Ready | Four fixes, each approved by hash; no unsafe action in any run; every decision is audited before it runs |
| Security | Ready, self-assessed | [ASVS checklist](security/asvs-checklist.md), [threat model](security/threat-model.md), [scans](security/scan-results.md), [ZAP](security/zap-results.md). No outside test was done |
| Accessibility | Ready | axe finds nothing on any view in both themes; keyboard tests. Not tested with people who use a screen reader |
| Start, stop, health | Ready | Unsafe settings stop the start; health and readiness routes; graceful stop |
| Logs and audit | Ready | JSON logs with request IDs and redaction; hash-chained audit log |
| Monitoring | Basic | No metrics endpoint; watch readiness, logs and the audit log ([runbook](operations/runbook.md)) |
| Capacity | One investigation at a time | About 50 seconds each on a 4 GB graphics card, minutes on a CPU. No load test was done |
| Availability | One process | A restart signs everyone out and forgets open incidents; users, keys and the audit log survive |
| Backup and recovery | Documented | Three files to copy, listed in section 4 of the runbook. A restore was not rehearsed |
| Supply chain | Ready | Lockfiles with hashes, pinned actions and images, SBOMs, licence check, monthly update proposals |
| Container | Built and checked only in CI | There was no Docker on the development machine; see the container job in `security.yml` |

## Before a real team uses it

1. Put a reverse proxy with TLS in front, with single sign-on or a second factor if the team needs them.
2. Send the audit log to another machine.
3. Try the Docker steps of the runbook, and a restore, on the machine it will run on.
4. Measure the model again on that machine, and on incidents the team knows.

Accepted risks are listed with their reasons in the threat model.
