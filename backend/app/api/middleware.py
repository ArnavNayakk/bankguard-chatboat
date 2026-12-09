"""HTTP middleware: correlation id, request-size limit, security headers, in-memory rate limiting.

Pure ASGI middleware (not BaseHTTPMiddleware) so streaming responses are not buffered."""

from __future__ import annotations

import json
import re
import time
import uuid
from collections import defaultdict, deque

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.context import RequestContext, reset_context, set_context
from app.core.errors import PayloadTooLarge

_SAFE_ID = re.compile(r"^[A-Za-z0-9\-]{8,64}$")

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (b"cache-control", b"no-store"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
]


async def _send_json(send: Send, status: int, body: dict, extra_headers: list | None = None) -> None:
    payload = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    headers += SECURITY_HEADERS + (extra_headers or [])
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


class CorrelationIdMiddleware:
    """Accepts a well-formed X-Request-ID or creates one; binds it to the request context and echoes
    it in the response so a customer-visible reference maps to a trace."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        rid = incoming if _SAFE_ID.match(incoming or "") else uuid.uuid4().hex
        token = set_context(RequestContext(correlation_id=rid))

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", rid.encode()))
                existing = {h[0].lower() for h in headers}
                headers += [h for h in SECURITY_HEADERS if h[0] not in existing]
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            reset_context(token)


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await _send_json(send, 413, {"error": {"code": "PAYLOAD_TOO_LARGE",
                                                   "message": "Request body is too large."}})
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise PayloadTooLarge("streamed body exceeded limit")
            return message

        await self.app(scope, limited_receive, send)


class RateLimitMiddleware:
    """Sliding-window limit on agent queries per bearer token (or client IP). In-memory and
    per-process -- adequate for the local prototype; production needs a shared store (Redis)."""

    def __init__(self, app: ASGIApp, per_minute: int, paths: tuple[str, ...]) -> None:
        self.app = app
        self.per_minute = per_minute
        self.paths = paths
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST" or not scope["path"].startswith(self.paths):
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        auth = headers.get(b"authorization", b"").decode("latin-1")
        client = scope.get("client") or ("unknown", 0)
        key = auth[-16:] if auth else client[0]
        now = time.monotonic()
        window = self._hits[key]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= self.per_minute:
            await _send_json(send, 429, {"error": {"code": "RATE_LIMITED",
                                                   "message": "Too many requests. Please wait a moment."}},
                             [(b"retry-after", b"60")])
            return
        window.append(now)
        await self.app(scope, receive, send)
