"""Process-local HTTP metrics without request bodies or user identifiers."""

import logging
import time
import uuid
from collections import defaultdict
from threading import Lock

log = logging.getLogger("nyvexa.requests")
_lock = Lock()
_stats = defaultdict(lambda: [0, 0.0])
_providers = defaultdict(int)
_tokens = defaultdict(int)


def record_provider(provider: str, success: bool) -> None:
    with _lock:
        _providers[(provider, "success" if success else "failure")] += 1


def record_usage(usage: dict) -> None:
    with _lock:
        _tokens["prompt"] += int(usage.get("prompt_tokens") or 0)
        _tokens["completion"] += int(usage.get("completion_tokens") or 0)


class RequestMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        start = time.monotonic()
        request_id = uuid.uuid4().hex
        status = 500

        async def wrapped(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [*message.get("headers", []),
                           (b"x-request-id", request_id.encode())]}
            await send(message)

        try:
            await self.app(scope, receive, wrapped)
        finally:
            elapsed = time.monotonic() - start
            route = getattr(scope.get("route"), "path", "unmatched")
            key = (scope["method"], route, status)
            with _lock:
                _stats[key][0] += 1
                _stats[key][1] += elapsed
            log.info("request_id=%s method=%s route=%s status=%s duration_ms=%.1f",
                     request_id, key[0], route, status, elapsed * 1000)


def render_metrics() -> str:
    lines = ["# TYPE nyvexa_requests_total counter", "# TYPE nyvexa_request_seconds_sum counter",
             "# TYPE nyvexa_provider_attempts_total counter", "# TYPE nyvexa_tokens_total counter"]
    with _lock:
        for (method, route, status), (count, seconds) in sorted(_stats.items()):
            labels = f'method="{method}",route="{route}",status="{status}"'
            lines.append(f"nyvexa_requests_total{{{labels}}} {count}")
            lines.append(f"nyvexa_request_seconds_sum{{{labels}}} {seconds:.6f}")
        for (provider, result), count in sorted(_providers.items()):
            lines.append(f'nyvexa_provider_attempts_total{{provider="{provider}",result="{result}"}} {count}')
        for kind, count in sorted(_tokens.items()):
            lines.append(f'nyvexa_tokens_total{{kind="{kind}"}} {count}')
    return "\n".join(lines) + "\n"
