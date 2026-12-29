"""HTTP mode configuration for the futuresearch MCP server."""

from __future__ import annotations

import logging
import os
import time as _time
from typing import Any
from urllib.parse import urlparse

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.server import lifespan_wrapper
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from redis.asyncio import Redis
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from futuresearch_mcp.app import http_lifespan, no_auth_http_lifespan
from futuresearch_mcp.auth import FuturesearchAuthProvider, SupabaseTokenVerifier
from futuresearch_mcp.config import settings
from futuresearch_mcp.middleware import (
    BodySizeLimitMiddleware,
    RateLimitMiddleware,
    RegistrationGuardMiddleware,
    SecurityHeadersMiddleware,
    get_client_ip,
    get_peer_ip,
)
from futuresearch_mcp.redis_store import get_redis_client
from futuresearch_mcp.request_context import request_context
from futuresearch_mcp.routes import api_download, api_progress
from futuresearch_mcp.templates import UNIFIED_HTML
from futuresearch_mcp.uploads import proxy_upload

logger = logging.getLogger(__name__)


def configure_http_mode(
    *,
    mcp: MCPServer,
    no_auth: bool,
    mcp_server_url: str,
) -> None:
    """Configure the MCP server for HTTP transport."""
    if not no_auth:
        missing = []
        if not settings.supabase_url:
            missing.append("SUPABASE_URL")
        if not settings.supabase_anon_key:
            missing.append("SUPABASE_ANON_KEY")
        if not settings.mcp_server_url:
            missing.append("MCP_SERVER_URL")
        if missing:
            raise RuntimeError(
                f"HTTP auth mode requires these environment variables: {', '.join(missing)}"
            )

    redis_client = get_redis_client()
    auth_provider: FuturesearchAuthProvider | None = None
    if no_auth:
        lifespan = no_auth_http_lifespan
    else:
        lifespan = http_lifespan
        verifier = SupabaseTokenVerifier(
            settings.supabase_url,
            redis=redis_client,
            supabase_anon_key=settings.supabase_anon_key,
        )
        auth_provider = FuturesearchAuthProvider(
            redis=redis_client,
            token_verifier=verifier,
        )
        _configure_mcp_auth(mcp, auth_provider, verifier)

    mcp._lowlevel_server.lifespan = lifespan_wrapper(mcp, lifespan)

    if no_auth:
        # Disable DNS rebinding protection in --no-auth mode so Docker
        # internal hostnames (e.g. "mcp:8000") aren't rejected as invalid.
        transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=False,
        )
    else:
        transport_security = _transport_security()

    if not no_auth and (not settings.upload_secret or len(settings.upload_secret) < 32):
        raise RuntimeError(
            "UPLOAD_SECRET must be at least 32 characters in HTTP auth mode "
            "for encrypting sensitive values in Redis. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    if not no_auth and not settings.redis_password:
        raise RuntimeError(
            "REDIS_PASSWORD is not set — Redis is unauthenticated. "
            "Set REDIS_PASSWORD for production deployments."
        )
    if no_auth and not settings.redis_password:
        logger.warning(
            "REDIS_PASSWORD is not set — acceptable for local development only."
        )

    _register_widgets(mcp, mcp_server_url, settings.mcp_sandbox_url)
    _register_routes(mcp, redis_client, auth_provider if not no_auth else None)
    _wrap_http_app(mcp, redis_client, transport_security)


def _register_widgets(
    mcp: MCPServer, mcp_server_url: str, mcp_sandbox_url: str = ""
) -> None:
    """Register MCP App widget resources for HTTP mode."""
    connect_domains = [mcp_server_url]
    if mcp_sandbox_url and mcp_sandbox_url != mcp_server_url:
        connect_domains.append(mcp_sandbox_url)
    widget_csp = _ui_csp(connect_domains)

    @mcp.resource(
        "ui://futuresearch/session.html",
        mime_type="text/html;profile=mcp-app",
        meta={"ui": {"csp": widget_csp}},
    )
    def _session_ui_http() -> str:
        return UNIFIED_HTML


async def glama_well_known(_request: Request) -> Response:
    """Serve the Glama.ai connector claim file.

    Glama.ai indexes MCP servers and feeds part of the awesome-mcp-servers
    GitHub list. They verify ownership by fetching this file from the
    server's own domain, so the route must be public, unauthenticated,
    and live at the well-known path on the production hostname.

    Returns 404 when no maintainer email is configured so dev/staging
    deployments don't accidentally publish a claim.
    """
    if not settings.glama_maintainer_email:
        return JSONResponse({"error": "Not found"}, status_code=404)
    return JSONResponse(
        {
            "$schema": "https://glama.ai/mcp/schemas/connector.json",
            "maintainers": [{"email": settings.glama_maintainer_email}],
        }
    )


def _register_routes(
    mcp: MCPServer,
    redis: Redis,
    auth_provider: FuturesearchAuthProvider | None,
) -> None:
    """Register REST endpoints for widget polling, CSV download, health, and auth."""
    mcp.custom_route("/api/progress/{task_id}", ["GET", "OPTIONS"])(api_progress)
    mcp.custom_route("/api/results/{task_id}/download", ["GET", "OPTIONS"])(
        api_download
    )

    async def _health(_request: Request) -> Response:
        try:
            await redis.ping()  # pyright: ignore[reportGeneralTypeIssues]
        except Exception:
            return JSONResponse(
                {"status": "unhealthy", "redis": "unreachable"}, status_code=503
            )
        return JSONResponse({"status": "ok"})

    mcp.custom_route("/health", ["GET"])(_health)
    mcp.custom_route("/api/uploads/{upload_id}", ["PUT"])(proxy_upload)
    mcp.custom_route("/.well-known/glama.json", ["GET"])(glama_well_known)

    if auth_provider is not None:
        mcp.custom_route("/auth/start/{state}", ["GET"])(auth_provider.handle_start)
        mcp.custom_route("/auth/start/{state}/{provider}", ["GET"])(
            auth_provider.handle_provider_start
        )
        mcp.custom_route("/auth/password", ["POST"])(
            auth_provider.handle_password_login
        )
        mcp.custom_route("/auth/callback", ["GET"])(auth_provider.handle_callback)
        mcp.custom_route("/auth/consent", ["POST"])(auth_provider.handle_consent)


def _configure_mcp_auth(
    mcp: MCPServer,
    auth_provider: FuturesearchAuthProvider,
    verifier: SupabaseTokenVerifier,
) -> None:
    """Wire OAuth provider and JWT verifier into MCPServer."""
    mcp._auth_server_provider = auth_provider  # type: ignore[arg-type]
    mcp._token_verifier = verifier
    mcp.settings.auth = AuthSettings(
        issuer_url=AnyHttpUrl(settings.mcp_server_url),
        resource_server_url=AnyHttpUrl(settings.mcp_server_url),
        # SupabaseTokenVerifier checks the audience: Supabase tokens carry its own,
        # never our URL.
        validate_token_resource=False,
        # Registration stays open (MCP clients such as Claude register
        # themselves), but FuturesearchAuthProvider.register_client refuses
        # redirect URIs outside the allow-list in oauth_redirects.py.
        client_registration_options=ClientRegistrationOptions(enabled=True),
    )


def _transport_security() -> TransportSecuritySettings:
    """Accept only requests addressed to our own hostnames."""
    hostname = urlparse(settings.mcp_server_url).hostname or "localhost"
    allowed_hosts = [hostname]
    extra = os.environ.get("EXTRA_ALLOWED_HOSTS", "")
    if extra:
        allowed_hosts.extend(h.strip() for h in extra.split(",") if h.strip())
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )


def _ui_csp(connect_domains: list[str]) -> dict[str, str | list[str]]:
    """Build a CSP policy for MCP App widgets."""
    return {
        "resourceDomains": ["https://unpkg.com"],
        "connectDomains": connect_domains,
    }


class _RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Log inbound requests at INFO level with method, path, status, and timing."""

    async def dispatch(self, request, call_next):
        # Skip health check requests — k8s probes hit these every ~10s.
        if request.url.path == "/health":
            return await call_next(request)

        with request_context(
            user_agent=request.headers.get("user-agent", ""),
            conversation_id=request.headers.get("x-conversation-id", ""),
            cohort_account_id=request.headers.get("x-cohort-account-id", ""),
        ):
            start = _time.monotonic()
            response = await call_next(request)
            elapsed_ms = (_time.monotonic() - start) * 1000

            # Best-effort user_id for logging only (not a security boundary).
            # None in --no-auth mode, on non-MCP routes (/health, /download),
            # or when auth context isn't populated yet.  Logs "anon" when None.
            try:
                access_token = get_access_token()
                user_id = access_token.client_id if access_token else None
            except Exception:
                user_id = None

            logger.info(
                "HTTP %s %s -> %d (%.0fms) ip=%s peer=%s user=%s ua=%s",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
                # ip: the real client, as written by the ingress proxy from
                # the connection it accepted (see get_client_ip); peer: who
                # connected to us, i.e. that proxy.
                get_client_ip(request) or "-",
                get_peer_ip(request) or "-",
                user_id or "anon",
                request.headers.get("user-agent", "-"),
            )
            return response


def _wrap_http_app(
    mcp: MCPServer,
    redis_client: Redis,
    transport_security: TransportSecuritySettings,
) -> None:
    """Set the transport options and wrap the ASGI app with request logging, rate
    limiting, and security headers."""
    _original = mcp.streamable_http_app

    def _wrapped(**options: Any):
        # MCPServer.run() passes every transport option, mostly defaults. Ours are
        # set here so that they hold however the app is built.
        options |= {
            "stateless_http": True,
            "transport_security": transport_security,
        }
        app = _original(**options)
        if settings.rate_limit_enabled:
            app.add_middleware(
                RateLimitMiddleware,
                redis=redis_client,
                max_requests=settings.rate_limit_max_requests,
                window_seconds=settings.rate_limit_window_seconds,
            )
        else:
            logger.warning(
                "HTTP rate limiter DISABLED (rate_limit_enabled=false) — "
                "no per-client request cap on this transport"
            )
        # Inside the request log, so its 400/429 answers are logged too.
        app.add_middleware(RegistrationGuardMiddleware, redis=redis_client)
        app.add_middleware(_RequestLoggingMiddleware)
        # Pure-ASGI middlewares — outermost wraps first.
        # SecurityHeaders → BodySizeLimit → Starlette app
        asgi_app = BodySizeLimitMiddleware(
            app, max_bytes=settings.max_upload_size_bytes
        )
        asgi_app = SecurityHeadersMiddleware(asgi_app)
        return asgi_app

    mcp.streamable_http_app = _wrapped  # pyright: ignore[reportAttributeAccessIssue]
