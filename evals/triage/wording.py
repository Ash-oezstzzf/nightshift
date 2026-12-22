"""The simulator's alert and log lines said in other words, as if by other programs.

Used only for testing: no model here is ever trained on these lines. They were written by hand before the
first training run. Every trouble line of `nightshift.sim.logs` has one (checked by a test).
"""

from __future__ import annotations

import re
from functools import cache

LOG_LINES: dict[str, str] = {
    'unhandled exception in {func} (release {version}): Traceback: File "{file}", line {line}: {exc}': (
        "500 Internal Server Error since build {version}, raised at {file}:{line} [{func}] {exc}"
    ),
    "slow query {ms}ms from {service}: seq scan on {table} (rows={rows})": (
        "duration: {ms} ms, client={service}, full table read of {table}, {rows} tuples examined"
    ),
    "db query exceeded {ms}ms on {table}": "SELECT against {table} still running after {ms} ms",
    "request timed out after {ms}ms waiting for the database": "gave up on SQL result, {ms} ms elapsed",
    "pool near limit (active={active}/{max})": "{active} of {max} db handles checked out",
    "timed out waiting for a database connection after {ms}ms": (
        "no free db handle within {ms} ms, all of them are checked out"
    ),
    "ready check failed: not accepting connections on port {port}": "probe: nothing listens on tcp/{port}",
    "redis: connection refused ({host}:{port})": "ECONNREFUSED {host}:{port}",
    "cache unavailable, falling back to database for {what}": "key-value store unreachable, reading {what} from SQL",
    "payment provider timeout after {ms}ms (op={op})": "card processor did not reply to {op} within {ms} ms",
    "{flag} code path failed: {exc}": "variant {flag}=on raised {exc}",
    "worker exited with code 1: unhandled exception in {func}: {exc}": (
        "process died during startup, supervisor will respawn it: {exc} [{func}]"
    ),
    "rate limit exceeded for route {route} returning 429": "Too Many Requests: {route} throttled",
    "all workers busy: load at {load}% of normal capacity": "every thread is occupied, demand is {load}% of usual",
    "upstream connection reset by peer after {ms}ms": "ECONNRESET from upstream, {ms} ms",
    "deprecated config key '{key}' ignored; use '{new}'": "setting {key} has no effect any more, see {new}",
    "call to {callee} failed: {status} after {ms}ms": "HTTP {status} from {callee}, {ms} ms",
}
ALERT_LINES: dict[str, str] = {
    "error_rate_high": "{node}: {value:.1%} of requests fail",
    "latency_high": "{node}: slowest 1% of requests take {value:.0f} ms, normally under {threshold:.0f}",
    "queue_backlog": "{node}: {value:.0f} messages waiting",
    "crash_looping": "{node}: {value:.0f} process starts within five minutes",
    "pool_saturated": "{node}: {value:.0%} of db handles in use",
}


@cache
def _reader(template: str) -> re.Pattern[str]:
    parts = re.split(r"\{(\w+)\}", template)
    return re.compile("".join(f"(?P<{p}>.+?)" if i % 2 else re.escape(p) for i, p in enumerate(parts)) + r"\Z")


def reworded(template: str, message: str) -> str:
    """The same line in other words. A cut line whose values cannot be read back stays as it is."""
    match = _reader(template).match(message)
    return LOG_LINES[template].format(**match.groupdict()) if match else message
