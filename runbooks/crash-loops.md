# Crash loops and an orders backlog

A new version of a service exits on start, gets restarted, and exits again.

## Symptoms

- crash_looping: 1-3 restarts a minute on one service; its request rate falls near zero.
- ERROR "worker exited with code 1: unhandled exception in ..." followed by "starting <service>
  <version>", over and over, naming the new version.
- For orders-worker: orders-queue depth grows every minute and queue_backlog fires; checkout
  keeps working because it only publishes to the queue.

## Checks

- list_changes for the service: a deploy (often a minor version bump) just before the restarts.
- query_metrics restarts and rps for the service; queue_depth for orders-queue.
- A queue backlog without restarts points to a slow worker (pool or database trouble) instead.

## Mitigation

rollback_deploy on the crashing service to the version it ran before the deploy. Restarting does
not help: the new version crashes again. The queue drains within a few minutes after the rollback.

## Follow-up

Add a start-up smoke test to the release pipeline and alert on restarts per minute.
