"""Emit one bounded log event per API request for operational diagnosis."""

import logging
from time import monotonic
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("uvicorn.error.indoflow.requests")
# The host asks these every few seconds. Only an answer that is not healthy is worth a line.
HEALTH_PATHS = {"/health", "/health/live"}


def hide_healthy_checks(record: logging.LogRecord) -> bool:
    """Filter for uvicorn's access log, whose arguments are client, method, path, HTTP version and status."""
    args = record.args
    return not (isinstance(args, tuple) and len(args) == 5 and args[2] in HEALTH_PATHS and args[4] < 400)


logging.getLogger("uvicorn.access").addFilter(hide_healthy_checks)


class RequestTelemetry:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = monotonic()
        request_id = uuid4().hex
        status = 500

        async def observe(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, observe)
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            if route not in HEALTH_PATHS or status >= 400:
                level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
                logger.log(level, "request_id=%s method=%s route=%s status=%d elapsed_ms=%.1f",
                           request_id, scope["method"], route, status, 1000 * (monotonic() - started))
