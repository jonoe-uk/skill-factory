# Security middleware, rate limiting and observability

## Request context + security headers (pure ASGI)

One middleware that assigns a request ID, adds security headers, and writes an access
log line. It's pure ASGI, so it works with streaming responses and keeps `contextvars`.

```python
# app/middleware.py
from __future__ import annotations

import logging
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.observability import accept_request_id, request_id_var, user_var

log = logging.getLogger("app.http")

SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    # A JSON API serves no HTML, so it can deny everything.
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"cache-control", b"no-store"),
]
HSTS = (b"strict-transport-security", b"max-age=63072000; includeSubDomains")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, hsts: bool = False) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        request_id = accept_request_id(headers.get(b"x-request-id", b"").decode("latin-1") or None)
        rid_token = request_id_var.set(request_id)
        user_token = user_var.set("-")
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                raw = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"]
                raw.append((b"x-request-id", request_id.encode()))
                present = {k.lower() for k, _ in raw}
                raw.extend(h for h in SECURITY_HEADERS if h[0] not in present)  # a route may override
                if self.hsts:
                    raw.append(HSTS)
                message["headers"] = raw
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            log.info("request", extra={
                "method": scope.get("method"),
                "path": scope.get("path"),          # path only: query strings can carry secrets
                "status": status_code,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            })
            request_id_var.reset(rid_token)
            user_var.reset(user_token)
```

If the API serves HTML (Swagger UI in development, a server-rendered page), relax the
CSP for those paths only. Swagger UI loads scripts from a CDN by default.

Send HSTS only in production behind TLS. Once a browser sees it, it refuses plain HTTP
for that host for the `max-age`.

## Structured logging

```python
# app/observability.py
import contextvars, json, logging, re, sys, uuid
from datetime import UTC, datetime
from typing import Any

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
user_var: contextvars.ContextVar[str] = contextvars.ContextVar("user", default="-")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9\-_.]{8,64}$")


def accept_request_id(incoming: str | None) -> str:
    """Trust the caller's ID only if well-formed, so it can't inject newlines or markup into logs."""
    return incoming if incoming and _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex


class JsonFormatter(logging.Formatter):
    RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
            "user": user_var.get(),
        }
        payload.update({k: v for k, v in record.__dict__.items() if k not in self.RESERVED and not k.startswith("_")})
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)  # our middleware logs requests
```

Log with `extra={...}` for fields, not f-strings, so they are queryable. Never log tokens,
passwords, full request bodies or personal data you don't need. Log the user's subject
ID, not their email, unless your retention policy allows it.

For metrics and traces, add OpenTelemetry (`opentelemetry-instrumentation-fastapi`) and
put the trace ID in the log payload the same way as the request ID.

## CORS

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,          # exact origins, from config
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    expose_headers=["X-Request-ID", "Retry-After"],
    max_age=600,
)
```

- `allow_origins=["*"]` together with `allow_credentials=True` lets any website make
  authenticated requests with your users' cookies. Starlette echoes the caller's origin
  in that case rather than refusing. Never combine them.
- CORS is a browser rule. It doesn't protect against curl or another server, so it's not
  an access control.
- If you use cookies, you also need CSRF protection (SameSite=Lax/Strict cookies plus a
  CSRF token or an `Origin` check on unsafe methods).

## Rate limiting

A per-user token bucket. In-process is correct for one replica. For several, keep the
same interface and back it with Redis (or use `slowapi` / `limits` with a Redis store).

```python
import threading, time
from dataclasses import dataclass


@dataclass
class _Bucket:
    tokens: float
    updated: float


class RateLimiter:
    def __init__(self, per_minute: int, burst: int) -> None:
        self.rate = per_minute / 60.0
        self.capacity = float(max(burst, 1))
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def check(self, key: str, now: float | None = None) -> tuple[bool, float]:
        """Consume one token. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            b = self._buckets.setdefault(key, _Bucket(self.capacity, now))
            b.tokens = min(self.capacity, b.tokens + (now - b.updated) * self.rate)
            b.updated = now
            if b.tokens >= 1:
                b.tokens -= 1
                return True, 0.0
            return False, (1 - b.tokens) / self.rate if self.rate else 60.0
```

Key by user subject for authenticated routes, and by client IP for login and signup.
Behind a proxy, use the real client IP from `--proxy-headers` with `--forwarded-allow-ips`
set to the proxy's addresses. Otherwise every request appears to come from the proxy,
or a client can forge `X-Forwarded-For`.
The `now` parameter lets tests drive the clock without sleeping. This dict grows with
the number of users; for a large user base, evict idle buckets or use Redis with TTLs.

## Request size

Bound inputs in the models (`max_length` on strings, `max_length` on lists). Set a body
size limit at the proxy (nginx `client_max_body_size`) as well, because FastAPI reads the
whole body before validating it. For uploads, use `UploadFile` (spooled to disk) and
check size and type before processing.

## Audit log

For security-relevant actions (sign-in, permission denied, data export, admin changes,
rate-limit hits), write a structured record: timestamp, request ID, user subject, role,
action, target, outcome. Store it somewhere the application role can append to but not
edit, and expose it only through an admin route.

## OWASP API Top 10, where each is handled

| Risk | Handled by |
|---|---|
| API1 Broken object-level authorization | owner-scoped queries, 404 on miss (`auth.md`) |
| API2 Broken authentication | PyJWT with fixed algorithms, aud, iss, required claims, max age |
| API3 Broken object property-level authorization | separate output models, `extra="forbid"` inputs |
| API4 Unrestricted resource consumption | rate limits, bounded fields, page-size caps, timeouts |
| API5 Broken function-level authorization | role dependencies, router-level dependencies for admin |
| API6 Unrestricted access to sensitive flows | per-account and per-IP limits on login, signup, reset |
| API7 SSRF | never fetch a user-supplied URL without an allowlist |
| API8 Security misconfiguration | settings validator, headers, CORS, docs off in production |
| API9 Improper inventory management | versioned prefixes, OpenAPI kept in CI, remove dead routes |
| API10 Unsafe consumption of APIs | validate third-party responses with Pydantic, set timeouts |
