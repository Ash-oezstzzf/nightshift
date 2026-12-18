# Database connection pool exhaustion

A service holds on to database connections (for example a leak on an error path). Its pool fills
up over several minutes, then requests wait for a connection and time out.

## Symptoms

- pool_util climbing steadily on one service, then pool_saturated.
- WARN "pool near limit (active=a/max)", then ERROR "timed out waiting for a database connection".
- Errors and p99 latency rise only after the pool is full. Usually no deploy or change lines up.
- Postgres itself stays mostly healthy; other services using it are fine.

## Checks

- query_metrics pool_util for the service: a steady climb rather than a step points to a leak.
- list_changes: no matching deploy is typical. If a deploy did line up and postgres shows slow
  queries, see the slow queries runbook instead.

## Mitigation

restart_service on the service whose pool is full. The restart releases the leaked connections;
pool use returns to normal at once. Rolling back or scaling does not stop a leak.

## Follow-up

Find and fix the leak (connections not returned on an error path), and add an alert on pool_util
trend before it saturates.
