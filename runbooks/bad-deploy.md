# Errors after a deploy

A new version of a service fails part of its requests. This is the most common cause of a sudden
error-rate jump on one service.

## Symptoms

- error_rate_high on one service, starting within a minute or two of a deploy of that service.
- ERROR logs with a stack-trace-like message that names a file, a function and the new release,
  for example "unhandled exception in compute_total (release v2.3.1)".
- Callers (api-gateway, web, checkout for its dependencies) show smaller error rates and
  "call to <service> failed: 503" lines.

## Checks

- list_changes for the service: is there a deploy just before the metric's change_tick?
- search_logs with service and level ERROR: does the top pattern name the new release?
- query_metrics error_rate: did it step up at the deploy and stay up?
- Make sure the deploy is on the failing service. A deploy elsewhere at a similar time is often a
  red herring; a service whose own error rate is flat is not the cause.

## Mitigation

rollback_deploy on the failing service with to_version set to the version it ran before the bad
deploy (the deploy's from_version). Errors should fall within two minutes.

## Follow-up

Add a test for the failing code path before the version is deployed again. Check that the canary
step would have caught the error rate.
