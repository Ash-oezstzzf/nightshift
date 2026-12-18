# Slow database queries

A new version runs a query that scans a whole table. Postgres slows down, the service's latency
and connection-pool use climb, and a few requests time out.

## Symptoms

- latency_high on postgres and on one service that uses the database.
- postgres WARN lines "slow query ... from <service>: seq scan on <table>". The line names the
  service that sent the query.
- The service logs "db query exceeded ...ms" and some "request timed out ... waiting for the
  database". Its pool_util rises but errors stay small.

## Checks

- search_logs on postgres with query "slow query" to see which service and table it names.
- list_changes for that service: a deploy just before postgres p99 rose is the likely cause.
- If no service deploy lines up, consider pool exhaustion or a cache outage (which also loads the
  database) instead.

## Mitigation

rollback_deploy on the service named in the slow-query lines, to the version it ran before the
deploy. Postgres latency falls within a few minutes.

## Follow-up

Add the missing index or rewrite the query, and add a query-plan check to the release checklist.
