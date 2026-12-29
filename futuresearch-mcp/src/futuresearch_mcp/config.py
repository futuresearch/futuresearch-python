from __future__ import annotations

import ipaddress
import logging
import re
from functools import lru_cache
from urllib.parse import urlparse

from pydantic import AliasChoices, Field, PositiveInt, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    transport: str = Field(default="stdio")

    futuresearch_api_url: str = Field(
        default="https://futuresearch.ai/api/v0",
        validation_alias=AliasChoices("FUTURESEARCH_API_URL"),
    )
    preview_size: int = Field(default=1000)
    max_schema_properties: int = Field(
        default=50,
        description="Maximum number of properties allowed in a response schema",
    )
    token_budget: int = Field(
        default=10000,
        description="Target token budget per page of inline results",
    )

    redis_host: str = Field(default="localhost")
    redis_port: int = Field(default=6379)
    redis_db: int = Field(default=13)
    redis_password: str | None = Field(default=None, repr=False)
    redis_ssl: bool = Field(
        default=False,
        description="Enable TLS for Redis connections. Required when Redis is on a separate host.",
    )
    redis_sentinel_endpoints: str | None = Field(
        default=None, description="Comma-separated host:port pairs"
    )
    redis_sentinel_master_name: str | None = Field(default=None)

    trust_proxy_headers: bool = Field(
        default=False,
        description="Trust the header named by trusted_ip_header for client IP. "
        "Enable only when behind a trusted reverse proxy.",
    )
    trust_private_proxy_peers: bool = Field(
        default=True,
        description="When the directly connected peer has a private address "
        "(the in-cluster ingress proxy), take the client IP from X-Real-Ip, "
        "falling back to the last X-Forwarded-For entry: the values the "
        "proxy itself writes from the connection it accepted. "
        "Headers from a public peer are never read. Turn off where clients "
        "connect straight from a private network with no proxy in between, "
        "since such a client could then choose its own rate-limit key. "
        "Ignored when trust_proxy_headers is set. See middleware.get_client_ip.",
    )
    trusted_ip_header: str = Field(
        default="X-Forwarded-For",
        description="HTTP header containing the real client IP, read only when "
        "trust_proxy_headers is set. Use 'CF-Connecting-IP' only when every "
        "request really passes through Cloudflare (mcp.futuresearch.ai does "
        "not); 'X-Forwarded-For' behind GKE/nginx.",
    )

    # HTTP-only settings — unused in stdio mode
    mcp_server_url: str = Field(default="")
    mcp_sandbox_url: str = Field(
        default="",
        description="URL reachable from the agent sandbox for curl commands. "
        "Falls back to mcp_server_url if empty.",
    )
    supabase_url: str = Field(default="")
    supabase_anon_key: str = Field(default="", repr=False)
    supabase_gateway_key: str = Field(
        default="",
        repr=False,
        description="Sent as x-fs-gateway on database API calls made with a user's "
        "token. The database refuses them without it once the check is enforced.",
    )

    registration_rate_limit: PositiveInt = Field(
        default=10,
        description="Max registrations/authorizations per IP per rate window",
    )
    registration_rate_window: PositiveInt = Field(
        default=60,
        description="Rate limit sliding window in seconds",
    )

    # Email+password login (POST /auth/password). The password grant is made
    # server-side, so Supabase sees only our egress IP and its own per-IP
    # limits do nothing: these are the only brakes on password guessing here.
    password_rate_window: PositiveInt = Field(
        default=900,
        description="Fixed window in seconds for the password login limits.",
    )
    password_rate_limit_per_ip: PositiveInt = Field(
        default=10,
        description="Max password login attempts per client IP per window.",
    )
    password_rate_limit_per_email: PositiveInt = Field(
        default=5,
        description="Max password login attempts per target email per window, "
        "from any IP.",
    )
    password_rate_limit_global: PositiveInt = Field(
        default=300,
        description="Ceiling on password login attempts per window across all "
        "clients and pods. Holds even when the client IP is spoofed or rotated.",
    )

    # Dynamic client registration (POST /register, RegistrationGuardMiddleware).
    dcr_rate_window: PositiveInt = Field(
        default=600,
        description="Fixed window in seconds for the client registration limits.",
    )
    dcr_rate_limit_per_ip: PositiveInt = Field(
        default=60,
        description="Max client registration requests per client IP per window. "
        "Generous because hosted MCP clients register for many users from a "
        "few shared addresses.",
    )
    dcr_rate_limit_global: PositiveInt = Field(
        default=600,
        description="Ceiling on client registration requests per window across "
        "all clients and pods.",
    )
    dcr_max_body_bytes: PositiveInt = Field(
        default=65_536,
        description="Maximum size of a client registration request body.",
    )

    # Request rate limiting on the /mcp transport (RateLimitMiddleware).
    # Distinct from registration_rate_limit above, which guards the OAuth
    # endpoints only.
    rate_limit_enabled: bool = Field(
        default=True,
        description="Enable the per-client-IP rate limiter on the HTTP transport. "
        "NB: when trust_proxy_headers is False the limiter keys on the direct "
        "peer IP, which behind an ingress is the PROXY's IP — so every client "
        "shares one bucket. Disabling is a valid stopgap while that is true; "
        "the durable fix is to key on the real client (see trust_proxy_headers).",
    )
    rate_limit_max_requests: PositiveInt = Field(
        default=100,
        description="Max requests per client key per rate_limit_window_seconds "
        "on the HTTP transport.",
    )
    rate_limit_window_seconds: PositiveInt = Field(
        default=60,
        description="Fixed window, in seconds, for rate_limit_max_requests.",
    )

    access_token_ttl: PositiveInt = Field(
        default=3300,
        description="Access token TTL in seconds (55 min, before Supabase JWT 1h expiry)",
    )
    auth_code_ttl: PositiveInt = Field(
        default=300,
        description="Authorization code TTL in seconds",
    )
    pending_auth_ttl: PositiveInt = Field(
        default=600,
        description="Pending authorization TTL in seconds",
    )
    client_registration_ttl: PositiveInt = Field(
        default=2_592_000,
        description="Client registration TTL in seconds (30 days). Renewed "
        "every time the client is issued tokens.",
    )
    unused_client_registration_ttl: PositiveInt = Field(
        default=86_400,
        description="TTL in seconds of a client registration that has not yet "
        "completed a token exchange (1 day). The first token issue extends it "
        "to client_registration_ttl.",
    )
    max_redirect_uris_per_client: PositiveInt = Field(
        default=10,
        description="Maximum number of redirect URIs one client may register.",
    )
    mcp_allowed_redirect_hosts: str = Field(
        default="claude.ai,claude.com",
        description="Comma-separated hostnames that OAuth clients may use as "
        "https redirect targets, matched exactly (no wildcards, no subdomains). "
        "Loopback redirects (http://127.0.0.1, http://localhost, http://[::1], "
        "any port) are always allowed for desktop and CLI clients (RFC 8252).",
    )
    refresh_token_ttl: PositiveInt = Field(
        default=604_800,
        description="Refresh token TTL in seconds (7 days)",
    )
    max_inline_rows: int = Field(
        default=5000,
        description="Maximum rows allowed in inline data (list[dict]).",
    )
    auto_page_size_threshold: int = Field(
        default=10,
        description="If total rows <= this value, skip asking the user for page_size and load all rows directly.",
    )
    include_partial_rows: bool = Field(
        default=False,
        description="Include newly completed rows in progress responses. "
        "When true, row data is returned alongside status counts and agent summaries.",
    )

    # Upload settings (HTTP mode only)
    upload_secret: str = Field(
        default="",
        description="Secret for encrypting sensitive values (tokens) at rest in Redis. Required in HTTP mode.",
        repr=False,
    )
    max_upload_size_bytes: int = Field(
        default=50 * 1024 * 1024,
        description="Maximum upload file size in bytes (50 MB).",
    )
    max_fetch_size_bytes: int = Field(
        default=50 * 1024 * 1024,
        description="Maximum response size when fetching CSV from a URL (50 MB).",
    )

    fetch_blocked_cidrs: str = Field(
        default="34.118.224.0/20",
        description="Comma-separated CIDRs that URL fetching must never connect "
        "to, on top of the built-in private/loopback/link-local/reserved ranges. "
        "For address space that looks public but is internal where the server "
        "runs: add your cluster's pod and service ranges. The range GKE "
        "assigns to Services (the default here) is always blocked, whatever "
        "this is set to.",
    )

    futuresearch_api_key: str | None = Field(
        default=None,
        repr=False,
        validation_alias=AliasChoices("FUTURESEARCH_API_KEY"),
    )

    # Discoverability: Glama.ai indexes MCP servers and powers part of the
    # awesome-mcp-servers GitHub list. Publishing this file at
    # /.well-known/glama.json proves we own the listing so we can claim it.
    glama_maintainer_email: str = Field(
        default="",
        description="Email published at /.well-known/glama.json to claim the "
        "Glama.ai connector listing. Must match the Glama account email. "
        "Empty value disables the endpoint (returns 404).",
    )

    @property
    def is_http(self) -> bool:
        return self.transport == "streamable-http"

    @property
    def is_stdio(self) -> bool:
        return self.transport == "stdio"

    @field_validator("mcp_server_url", "supabase_url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        v = v.rstrip("/")
        if not v:
            return v
        parsed = urlparse(v)
        host = (parsed.hostname or "").lower()
        is_local = host in ("localhost", "127.0.0.1", "::1", "host.docker.internal")
        if not is_local and parsed.scheme != "https":
            raise ValueError(
                f"Non-localhost URLs must use https:// (got {parsed.scheme}://)"
            )
        return v

    @field_validator("mcp_allowed_redirect_hosts")
    @classmethod
    def _validate_redirect_hosts(cls, v: str) -> str:
        # Fail at startup on anything that is not a bare hostname, so a typo
        # (a scheme, a path, a wildcard) cannot silently widen or break the list.
        hosts = [h.strip().lower() for h in v.split(",") if h.strip()]
        for host in hosts:
            if not re.fullmatch(
                r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", host
            ):
                raise ValueError(
                    f"MCP_ALLOWED_REDIRECT_HOSTS entries must be bare hostnames "
                    f"such as claude.ai (got {host!r})"
                )
        return ",".join(hosts)

    @property
    def allowed_redirect_hosts(self) -> frozenset[str]:
        return frozenset(h for h in self.mcp_allowed_redirect_hosts.split(",") if h)

    @field_validator("fetch_blocked_cidrs")
    @classmethod
    def _validate_cidrs(cls, v: str) -> str:
        # Fail at startup, not on the first fetch, if the list is malformed.
        for part in v.split(","):
            if part.strip():
                ipaddress.ip_network(part.strip(), strict=False)
        return v

    @model_validator(mode="after")
    def _warn_sandbox_url_fallback(self) -> Settings:
        """Warn when mcp_sandbox_url falls back to a localhost mcp_server_url.

        In HTTP mode, if mcp_server_url is localhost (needed for the OAuth
        HTTPS exemption) and mcp_sandbox_url is empty, presigned upload URLs
        will point to localhost — unreachable from a separate agent container.
        """
        if not self.is_http or self.mcp_sandbox_url:
            return self
        parsed = urlparse(self.mcp_server_url)
        host = (parsed.hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "::1"):
            logger.warning(
                "MCP_SANDBOX_URL is empty and MCP_SERVER_URL is %s. "
                "Upload curl commands will use localhost, which is unreachable "
                "from a separate agent container. Set MCP_SANDBOX_URL to a "
                "host-reachable URL (e.g. http://host.docker.internal:8100).",
                self.mcp_server_url,
            )
        return self

    @model_validator(mode="after")
    def _require_redis_ssl_for_remote(self) -> Settings:
        host = (self.redis_host or "").lower()
        is_local = host in ("localhost", "127.0.0.1", "::1", "", "redis")
        if not is_local and not self.redis_ssl:
            if self.is_http:
                raise ValueError(
                    f"Redis host {self.redis_host} is remote but redis_ssl=False. "
                    "Enable redis_ssl for non-localhost Redis in HTTP mode."
                )
            logger.warning(
                "Redis host %s is remote but redis_ssl=False — traffic is unencrypted.",
                self.redis_host,
            )
        return self


@lru_cache
def _get_settings():
    settings_instance = Settings()  # pyright: ignore[reportCallIssue]
    return settings_instance


settings = _get_settings()
