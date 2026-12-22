"""The container's HEALTHCHECK: exit 0 when GET /api/v1/health answers, 1 otherwise.

Why a script and not curl: the slim image has no curl, and the server refuses a Host header that is not
on its allow-list. Once NIGHTSHIFT_ALLOWED_HOSTS names the public host, a probe that says "127.0.0.1"
would get 400 and a healthy container would be reported as unhealthy, so the probe connects to loopback
and sends the first allowed host. Standard library only.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
from collections.abc import Mapping

PATH = "/api/v1/health"
TIMEOUT_S = 3.0


def target(env: Mapping[str, str]) -> tuple[int, str]:
    """The port to connect to and the Host header to send, read the way config.py reads them."""
    port = int(env.get("NIGHTSHIFT_PORT", "").strip() or "8000")
    hosts = [h.strip() for h in env.get("NIGHTSHIFT_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return port, hosts[0] if hosts else "127.0.0.1"


def healthy(port: int, host: str, timeout: float = TIMEOUT_S) -> bool:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", PATH, headers={"Host": host})
        response = connection.getresponse()
        body = json.loads(response.read(4096))
        return response.status == 200 and isinstance(body, dict) and body.get("status") == "ok"
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        connection.close()


def main() -> int:
    try:
        port, host = target(os.environ)
    except ValueError:
        print("NIGHTSHIFT_PORT is not a number", file=sys.stderr)
        return 1
    return 0 if healthy(port, host) else 1


if __name__ == "__main__":
    raise SystemExit(main())
