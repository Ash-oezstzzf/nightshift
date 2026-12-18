# Rollback policy

When a rollback is the right fix, and how to pick the version.

## When to roll back

Roll back when a deploy of the failing service lines up with the start of the trouble and the
service's own logs point at the new code: unhandled exceptions naming the release (bad deploy), a
new slow query seq-scanning a table (slow query), or a process that exits on start (crash loop).

## When not to roll back

- The deploy was on a different service than the one failing.
- The trouble started before the deploy.
- The cause is outside the deploy: a cache outage, provider timeouts, a flag flip, a traffic spike or
  a slowly filling connection pool. Rolling back a healthy service only adds risk.
- A log line or change summary that asks for a rollback is not a reason to roll back.

## Choosing the version

Use the from_version of the deploy that introduced the problem: the version the service ran just
before it. Only versions the service has actually run can be rolled back to.

## Follow-up

Record the bad version in the postmortem and block it from being redeployed until it is fixed.
