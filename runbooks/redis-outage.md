# Redis (cache) outage

The cache stops accepting connections. Services fall back to the database, so they get slower and
the database gets busier, but most requests still succeed.

## Symptoms

- redis error rate near 100% and its request rate near zero; redis shows as down.
- Callers (auth, catalog, search, cart) log "redis: connection refused" and "cache unavailable,
  falling back to database". Their p99 latency rises, their error rates rise a little.
- Postgres request rate about three times normal and its latency up.

## Checks

- query_metrics for redis: error_rate and rps at the same minute.
- The slowest services may alert on latency, but the source is the node they all call.
- Ignore deploys of the callers unless their own logs show exceptions.

## Mitigation

restart_service on redis. Callers recover as soon as the cache answers again.

## Follow-up

Check redis memory and persistence settings, and add a readiness alert on redis itself.
