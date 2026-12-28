"""HTTP middleware for the FutureSearch MCP server."""

from __future__ import annotations

import ipaddress
import json
import logging
import time

from redis.asyncio import Redis
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from futuresearch_mcp.config import settings
from futuresearch_mcp.redis_store import build_key

logger = logging.getLogger(__name__)

_SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (b"cache-control", b"no-store"),
]


def _parse_ip(value: str | None) -> str | None:
    """Return ``value`` as a normalised IP address, or None if it is not one."""
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def _is_private_peer(host: str | None) -> bool:
    """True when the directly connected peer is on a private network.

    Covers RFC 1918 (the cluster's pod and node ranges), loopback, link-local
    and their IPv6 equivalents.
    """
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


def get_peer_ip(request: Request) -> str | None:
    """The address of the directly connected peer (the proxy, behind an ingress)."""
    return request.client.host if request.client else None


def get_client_ip(request: Request) -> str | None:
    """Best-effort address of the real client, for logs and rate-limit keys.

    In order:

    1. ``settings.trust_proxy_headers`` (explicit opt-in): the header named by
       ``settings.trusted_ip_header`` is trusted from any peer; for
       multi-value headers the first (leftmost) entry is used. This is the
       only way ``CF-Connecting-IP`` is ever read.
    2. ``settings.trust_private_proxy_peers`` (default on): when the directly
       connected peer has a private address, read ``X-Real-Ip`` and fall back
       to the LAST (right-most) ``X-Forwarded-For`` entry. A value that does
       not parse as an IP address is ignored.
    3. Otherwise the direct peer address.

    Why (2) is safe in production. Requests reach the pod from the in-cluster
    Traefik pods (a 10.x peer), and Traefik is the internet-facing hop: the
    hostname resolves straight to its LoadBalancer, with no Cloudflare or
    other CDN in front. Our Traefik (v3.7.4, ``infra/charts/traefik``) sets
    neither ``forwardedHeaders.trustedIPs`` nor ``forwardedHeaders.insecure``
    on its entry points, and in that configuration it

    - deletes every client-supplied ``X-Forwarded-*`` header and
      ``X-Real-Ip``, underscore spellings included
      (``XForwarded.ServeHTTP`` -> ``DeleteXForwardedHeaders``),
    - sets ``X-Real-Ip`` to the address of the connection it accepted
      (``XForwarded.rewrite``), and
    - appends that same address to ``X-Forwarded-For`` when proxying
      (``pkg/proxy/httputil/proxy.go``), so it is the only, and in any case
      the last, entry.

    Source: https://github.com/traefik/traefik/blob/v3.7.4/pkg/middlewares/forwardedheaders/forwarded_header.go
    Docs: https://doc.traefik.io/traefik/reference/install-configuration/entrypoints/#forwarded-headers

    So both values are written by Traefik from the TCP peer and a client
    cannot choose them. Anything else a client sends is just a header:
    ``CF-Connecting-IP``, ``True-Client-IP`` and the left-most
    ``X-Forwarded-For`` entries are never read here.

    What this depends on, and what it does not cover:

    - The Traefik Service keeps ``externalTrafficPolicy: Local``. With
      ``Cluster`` Traefik would see a node address; every client would then
      share one key (wrong, but not spoofable).
    - Setting ``forwardedHeaders.insecure`` or broad ``trustedIPs`` on
      Traefik would make it pass client-supplied values through, and this
      function would then believe them.
    - Another workload inside the cluster that connects to the pod directly
      can send any ``X-Real-Ip`` it likes. That is accepted: the value is for
      logging and per-client throttling, never for authorisation, and the
      login limits also have a per-email and a global key that do not depend
      on it (see auth.py).

    A public peer never has its headers read.
    """
    peer = get_peer_ip(request)
    if settings.trust_proxy_headers:
        value = request.headers.get(settings.trusted_ip_header.lower())
        if value:
            return value.split(",")[0].strip()
    elif settings.trust_private_proxy_peers and _is_private_peer(peer):
        forwarded = request.headers.get("x-forwarded-for", "")
        for candidate in (
            request.headers.get("x-real-ip"),
            forwarded.rsplit(",", 1)[-1],
        ):
            if ip := _parse_ip(candidate):
                return ip
    return peer


async def hit_rate_limit(
    redis: Redis, scope: str, subject: str, *, limit: int, window_seconds: int
) -> int | None:
    """Count one hit against a fixed-window limit shared by all pods (Redis).

    Returns None while within the limit, else the seconds until the window
    ends (for ``Retry-After``). The window id is part of the key, so the
    counter always expires at the window boundary however steady the traffic.
    """
    now = int(time.time())
    key = build_key("ratelimit", scope, subject, str(now // window_seconds))
    async with redis.pipeline() as pipe:
        pipe.incr(key)
        pipe.expire(key, window_seconds)
        count, _ = await pipe.execute()
    if count > limit:
        return max(window_seconds - now % window_seconds, 1)
    return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Redis-based fixed-window rate limiter per client IP.

    Returns 429 with ``Retry-After`` header when the limit is exceeded.
    Redis is a hard dependency in HTTP mode — failures propagate.
    """

    def __init__(
        self,
        app,
        *,
        redis: Redis,
        max_requests: int = 100,
        window_seconds: int = 60,
    ) -> None:
        super().__init__(app)
        self._redis = redis
        self._max_requests = max_requests
        self._window_seconds = window_seconds

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path == "/health":
            return await call_next(request)

        client_ip = get_client_ip(request)
        if client_ip is None:
            return JSONResponse(
                {"detail": "Could not determine client IP"}, status_code=400
            )

        window_id = str(int(time.time()) // self._window_seconds)
        key = build_key("rate", client_ip, window_id)

        async with self._redis.pipeline() as pipe:
            pipe.incr(key)
            pipe.expire(key, self._window_seconds)
            count, _ = await pipe.execute()

        if count > self._max_requests:
            logger.warning("Rate limit exceeded for IP %s", client_ip)
            ttl = await self._redis.ttl(key)
            retry_after = max(ttl, 1)
            return JSONResponse(
                {"detail": "Rate limit exceeded"},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

        return await call_next(request)


class RegistrationGuardMiddleware:
    """Pure-ASGI guard in front of the MCP SDK's ``POST /register`` handler.

    Dynamic client registration is unauthenticated by design (RFC 7591), and
    the handler lives in the MCP SDK, so the protections sit here:

    - a per-client-IP limit and a global ceiling on registration requests
      (Redis fixed windows, shared by all pods), answered with 429;
    - a cap on the body size;
    - a body that is not a JSON object is answered with 400
      ``invalid_client_metadata``. The SDK handler calls ``request.json()``
      unguarded, which turned such a body into a 500.

    A request that passes is replayed to the wrapped app unchanged.
    """

    def __init__(self, app: ASGIApp, *, redis: Redis, path: str = "/register") -> None:
        self._app = app
        self._redis = redis
        self._path = path

    @staticmethod
    def _error(status: int, error: str, description: str, **headers: str) -> Response:
        return JSONResponse(
            {"error": error, "error_description": description},
            status_code=status,
            headers=headers,
        )

    async def _throttle(self, request: Request) -> Response | None:
        window = settings.dcr_rate_window
        client_ip = get_client_ip(request) or "unknown"
        # Per-IP first: a blocked address stops counting toward the ceiling,
        # so one noisy client cannot close registration for everybody.
        checks = (
            ("dcr-ip", client_ip, settings.dcr_rate_limit_per_ip),
            ("dcr-global", "all", settings.dcr_rate_limit_global),
        )
        for scope, subject, limit in checks:
            retry_after = await hit_rate_limit(
                self._redis, scope, subject, limit=limit, window_seconds=window
            )
            if retry_after is not None:
                logger.warning(
                    "Client registration rate limit exceeded scope=%s ip=%s",
                    scope,
                    client_ip,
                )
                return self._error(
                    429,
                    "too_many_requests",
                    "Too many client registrations. Try again later.",
                    **{"Retry-After": str(retry_after)},
                )
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["path"] != self._path
            or scope["method"] != "POST"
        ):
            await self._app(scope, receive, send)
            return

        if blocked := await self._throttle(Request(scope)):
            await blocked(scope, receive, send)
            return

        body = b""
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] != "http.request":
                return  # client went away
            body += message.get("body", b"")
            more_body = message.get("more_body", False)
            if len(body) > settings.dcr_max_body_bytes:
                response = self._error(
                    413, "invalid_client_metadata", "Request body is too large"
                )
                await response(scope, receive, send)
                return

        try:
            parsed = json.loads(body)
        except (ValueError, RecursionError):
            parsed = None
        if not isinstance(parsed, dict):
            response = self._error(
                400, "invalid_client_metadata", "Request body must be a JSON object"
            )
            await response(scope, receive, send)
            return

        replayed = False

        async def _replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self._app(scope, _replay, send)


class BodySizeLimitMiddleware:
    """Pure-ASGI middleware that enforces a max request body size.

    Wraps ``receive`` to track bytes and ``send`` to intercept the response
    when the limit is exceeded — even for chunked transfer-encoding requests
    that lack a Content-Length header.

    Only active on paths matching ``path_prefix``.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int,
        path_prefix: str = "/api/uploads/",
    ) -> None:
        self._app = app
        self._max_bytes = max_bytes
        self._path_prefix = path_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self._path_prefix):
            await self._app(scope, receive, send)
            return

        total = 0
        exceeded = False
        response_sent = False

        async def _limited_receive():
            nonlocal total, exceeded
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                total += len(body)
                if total > self._max_bytes:
                    exceeded = True
                    # Return empty terminal body so the inner app exits cleanly
                    return {"type": "http.request", "body": b"", "more_body": False}
            return message

        async def _filtered_send(message):
            nonlocal response_sent
            if not exceeded:
                await send(message)
                return
            if response_sent:
                # Already sent 413, suppress further sends from inner app
                return
            if message["type"] == "http.response.start":
                # Replace the inner app's response with our 413
                response_sent = True
                error_body = b'{"error": "File too large"}'
                await send(
                    {
                        "type": "http.response.start",
                        "status": 413,
                        "headers": [
                            [b"content-type", b"application/json"],
                            [b"content-length", str(len(error_body)).encode()],
                        ],
                    }
                )
                await send(
                    {
                        "type": "http.response.body",
                        "body": error_body,
                    }
                )

        await self._app(scope, _limited_receive, _filtered_send)


class SecurityHeadersMiddleware:
    """Pure-ASGI middleware that injects security headers into every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def _send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {h[0].lower() for h in headers}
                for name, value in _SECURITY_HEADERS:
                    if name not in existing:
                        headers.append([name, value])
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, _send_with_headers)
