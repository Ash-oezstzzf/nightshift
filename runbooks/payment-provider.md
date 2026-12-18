# Payment provider timeouts

The external card payment provider is slow or timing out. It is outside our control; we have no
metrics of its own and see it only through payments.

## Symptoms

- payments p99 latency near the 5000 ms client timeout and an error rate close to the share of
  charges that time out.
- payments ERROR "payment provider timeout after 5000ms (op=charge)".
- checkout error rate and p99 latency up; traces of POST /api/checkout show a slow or failed
  payment-provider.charge span.

## Checks

- get_traces with service payments and status error: is the failing span payment-provider.charge?
- list_changes for payments and checkout: if nothing changed on our side, the provider is the cause.
- A recent deploy of checkout or payments with its own exceptions would point elsewhere.

## Mitigation

set_flag on payments with flag payment_provider_fallback and value true. Charges go to the
fallback provider and errors stop. Do not roll back or restart payments: that does not help.

## Follow-up

Open a ticket with the provider, keep the fallback on until they confirm recovery, then switch it
off in a quiet hour.
