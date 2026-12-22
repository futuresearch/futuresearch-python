"""Which OAuth redirect URIs the MCP server will send authorization codes to.

Dynamic client registration lets anyone register a client, so a client's own
registered redirect URIs prove nothing. A redirect URI is accepted only when it
points at:

* an https host on the configured allow-list (``MCP_ALLOWED_REDIRECT_HOSTS``,
  default ``claude.ai`` and ``claude.com``, whose connectors call back to
  ``/api/mcp/auth_callback``), matched exactly; or
* a loopback address on any port (``127.0.0.1``, ``localhost``, ``[::1]``), for
  desktop and command-line clients that receive the code on a local listener
  (RFC 8252 section 7.3).

Anything else (other hosts, other schemes, userinfo, fragments) is refused.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from futuresearch_mcp.config import settings

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def redirect_uri_rejection(
    uri: str, allowed_hosts: frozenset[str] | None = None
) -> str | None:
    """Return why ``uri`` may not be used as a redirect target, or None if it may."""
    hosts = settings.allowed_redirect_hosts if allowed_hosts is None else allowed_hosts
    try:
        parts = urlsplit(uri)
        hostname = (parts.hostname or "").lower()
        port = parts.port  # raises ValueError on a malformed port
    except ValueError:
        return "redirect_uri is not a valid URL"

    reason: str | None = None
    if any(c.isspace() for c in uri) or "\\" in uri:
        reason = "redirect_uri is not a valid URL"
    elif parts.fragment or uri.endswith("#"):
        reason = "redirect_uri must not contain a fragment"
    elif "@" in parts.netloc:
        reason = "redirect_uri must not contain user information"
    elif not hostname:
        reason = "redirect_uri must have a host"
    elif hostname in LOOPBACK_HOSTS:
        if parts.scheme not in ("http", "https"):
            reason = "loopback redirect_uri must use http or https"
    elif parts.scheme != "https":
        reason = "redirect_uri must use https"
    elif port not in (None, 443):
        reason = "redirect_uri must not set a port"
    elif hostname not in hosts:
        reason = f"redirect_uri host {hostname} is not allowed"
    return reason


def is_allowed_redirect_uri(
    uri: str, allowed_hosts: frozenset[str] | None = None
) -> bool:
    return redirect_uri_rejection(uri, allowed_hosts) is None


def redirect_display_host(uri: str) -> str:
    """The redirect target as shown on the consent page."""
    parts = urlsplit(uri)
    hostname = (parts.hostname or "").lower()
    if hostname in LOOPBACK_HOSTS:
        port = f":{parts.port}" if parts.port else ""
        host = f"[{hostname}]" if ":" in hostname else hostname
        return f"{host}{port} (an application on this computer)"
    return hostname
