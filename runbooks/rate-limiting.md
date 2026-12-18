# Traffic spikes and gateway rate limiting

More traffic than a service's replicas can handle arrives on one route. The api-gateway protects
the service by answering 429 for part of the route's requests; 429s count as errors.

## Symptoms

- rps several times normal at web, api-gateway and one service (auth, catalog, search, cart or
  checkout).
- api-gateway WARN "rate limit exceeded for route ... returning 429" and error_rate_high on the
  gateway; the target service's p99 latency and pool use rise, its own errors stay low.
- No deploy or flag change explains it.

## Checks

- query_metrics rps for the target: compare current with baseline to get the multiplier.
- get_dependencies and the 429 route name tell you which service is behind the route.
- The gateway alerting is a symptom: the fix belongs to the service behind the limited route.

## Mitigation

scale_service on the target service. Replicas needed: at least ceil(normal replicas x traffic
multiplier x 0.75). For example 3 replicas at 4x traffic need 9. Fewer replicas leave the route
limited.

## Follow-up

Review autoscaling limits for the service and the gateway's per-route limits.
