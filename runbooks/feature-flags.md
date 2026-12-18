# Feature flag incidents

A feature flag switched away from its default turns on a code path that fails.

## Symptoms

- error_rate_high on the service that owns the flag, starting at a flag change.
- ERROR lines "<flag> code path failed: ..." that name the flag.
- No deploy of that service lines up.

## Checks

- list_changes: find the flag flip just before the error rate rose, and its old and new value.
- search_logs for the flag name on the owning service.
- Flags: new_pricing_engine and recommendations_v2 (catalog), one_click_checkout (checkout),
  search_typo_tolerance (search, on by default), orders_batch_mode (orders-worker).
- A flag flip whose service shows no errors is noise.

## Mitigation

set_flag on the owning service with the flag set back to its default value. Errors stop within
two minutes. payment_provider_fallback is a mitigation switch, not a feature: see the payment
provider runbook.

## Follow-up

Roll the feature out again behind a percentage rollout, with an error-rate guard.
