"""Utility functions for the futuresearch MCP server."""

import asyncio
import csv
import ipaddress
import json
import logging
import re
import socket
from functools import lru_cache
from io import StringIO
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pandas as pd

from futuresearch_mcp.config import settings

logger = logging.getLogger(__name__)

# ── SSRF protection ────────────────────────────────────────────
#
# Every server-side fetch of a caller-supplied URL must go through
# ``fetch_url_guarded`` (or at least ``_SSRFSafeTransport``). The transport
# is the enforcement point: it resolves the hostname once, refuses the
# request unless every resolved address is acceptable, and connects to the
# vetted address itself, so there is no second resolution to rebind.


class BlockedDestinationError(ValueError):
    """A fetch destination was refused by the SSRF guard."""


# Named explicitly so the result does not depend on the Python version's
# ``ipaddress`` tables; ``_is_blocked_ip`` also refuses anything that is not
# globally routable.
_BLOCKED_NETWORKS = [
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",  # "this network" / unspecified
        "10.0.0.0/8",  # RFC 1918
        "100.64.0.0/10",  # CGNAT (RFC 6598)
        "127.0.0.0/8",  # loopback
        "169.254.0.0/16",  # link-local, incl. cloud metadata 169.254.169.254
        "172.16.0.0/12",  # RFC 1918
        "192.168.0.0/16",  # RFC 1918
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved, incl. broadcast
        # Looks public but is the range GKE assigns to in-cluster Services.
        # Kept here as well as in the setting's default, so an operator who
        # overrides FETCH_BLOCKED_CIDRS cannot drop it by accident.
        "34.118.224.0/20",
        "::/128",  # unspecified
        "::1/128",  # loopback
        "64:ff9b::/96",  # NAT64: embeds an IPv4 address
        "2001::/32",  # Teredo: embeds an IPv4 address
        "2002::/16",  # 6to4: embeds an IPv4 address
        "fc00::/7",  # unique-local
        "fe80::/10",  # link-local
        "ff00::/8",  # multicast
    )
]

_BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata.google.internal"})

# Names that only mean something on a private network or inside a cluster.
_BLOCKED_HOSTNAME_SUFFIXES = (
    ".local",
    ".localhost",
    ".internal",
    ".cluster.local",
    ".svc",
)

_HOSTNAME_RE = re.compile(r"[a-z0-9._-]+")
# A final label that is a number ("2130706433", "0x7f.1", "127.1") makes the
# name an IPv4 address in a non-canonical spelling, which resolvers accept.
_NUMERIC_LABEL_RE = re.compile(r"[0-9]+|0x[0-9a-f]*")

# Restrict outbound fetches to standard HTTP(S) ports.
_ALLOWED_PORTS: frozenset[int] = frozenset({80, 443, 8080, 8443})

_MAX_REDIRECTS = 5

# Media types that are never tabular data. ``text/plain`` and
# ``application/octet-stream`` stay allowed (many hosts serve CSV that way),
# so the body is sniffed as well: see ``_check_tabular_body``.
_REJECTED_CONTENT_TYPE_PREFIXES = (
    "text/html",
    "application/xhtml",
    "text/xml",
    "application/xml",
    "application/openmetrics-text",
    "text/css",
    "text/javascript",
    "application/javascript",
    "application/pdf",
    "application/zip",
    "image/",
    "audio/",
    "video/",
    "font/",
)


@lru_cache(maxsize=8)
def _parse_cidrs(
    value: str,
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Parse a comma-separated CIDR list (``settings.fetch_blocked_cidrs``)."""
    return tuple(
        ipaddress.ip_network(part.strip(), strict=False)
        for part in value.split(",")
        if part.strip()
    )


def url_for_log(url: str | httpx.URL) -> str:
    """Return *url* for logging: complete, but without any ``user:pass@`` part."""
    try:
        parsed = httpx.URL(url)
        if parsed.userinfo:
            parsed = parsed.copy_with(userinfo=b"")
        return str(parsed)
    except Exception:
        # Not parseable as a URL (e.g. a local path): escape control characters.
        return repr(str(url))


def _validate_port(port: int | None) -> None:
    """Reject non-standard ports for outbound URL fetching.

    Default ports (omitted from the URL) are always allowed.
    Explicit ports must be in the ``_ALLOWED_PORTS`` allowlist.
    """
    if port is None:
        return  # Default port for the scheme — always allowed
    if port not in _ALLOWED_PORTS:
        raise BlockedDestinationError(
            f"Port {port} is not permitted for URL fetching. "
            f"Allowed: {sorted(_ALLOWED_PORTS)}"
        )


def _is_blocked_ip(addr: str) -> bool:
    """Check if an IP address is anything other than a public unicast address.

    Blocked: loopback, link-local, RFC 1918, CGNAT, unique-local, multicast,
    unspecified, reserved, IPv6 forms that embed an IPv4 address, and the
    operator's extra ranges (``settings.fetch_blocked_cidrs``).
    """
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return True  # unparseable → block
    # Unwrap IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1 → 127.0.0.1)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return True
    extra = _parse_cidrs(settings.fetch_blocked_cidrs)
    return any(
        ip.version == net.version and ip in net for net in (*_BLOCKED_NETWORKS, *extra)
    )


def _normalise_hostname(hostname: str) -> str:
    """Lower-case a hostname and drop one trailing dot; reject blocked names.

    IP literals pass through (their address is checked by the caller).
    """
    host = hostname.lower()
    if host.endswith("."):
        host = host[:-1]
    if not host or host in _BLOCKED_HOSTNAMES:
        raise BlockedDestinationError(f"Hostname is not permitted: {hostname}")
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass  # Not an IP literal — apply the name rules below
    labels = host.split(".")
    if (
        not _HOSTNAME_RE.fullmatch(host)
        or len(labels) < 2  # single-label: resolved through the search path
        or not all(labels)
        or host.endswith(_BLOCKED_HOSTNAME_SUFFIXES)
        or _NUMERIC_LABEL_RE.fullmatch(labels[-1])
    ):
        raise BlockedDestinationError(f"Hostname is not permitted: {hostname}")
    return host


async def _resolve_and_validate(hostname: str) -> str:
    """Resolve a hostname, validate all IPs, and return the first safe IP.

    For IP literals, validates directly and returns the canonical form.
    For DNS names, resolves via ``getaddrinfo`` (offloaded to a thread pool
    to avoid blocking the event loop) and checks every result: one blocked
    address refuses the whole name.

    The returned IP is used by ``_SSRFSafeTransport`` to **pin** the TCP
    connection, eliminating the TOCTOU gap between DNS validation and the
    actual ``connect()`` call.

    Raises:
        BlockedDestinationError: If the hostname is blocked, resolves to a
            blocked IP, or cannot be resolved.
    """
    host = _normalise_hostname(hostname)

    # Direct IP literal — validate without DNS resolution
    parsed_ip = None
    try:
        parsed_ip = ipaddress.ip_address(host)
    except ValueError:
        pass  # Not an IP literal — fall through to DNS

    if parsed_ip is not None:
        if _is_blocked_ip(host):
            raise BlockedDestinationError(f"Connection to blocked IP: {hostname}")
        # Unwrap IPv4-mapped IPv6 (e.g. ::ffff:8.8.8.8 → 8.8.8.8)
        if isinstance(parsed_ip, ipaddress.IPv6Address) and parsed_ip.ipv4_mapped:
            parsed_ip = parsed_ip.ipv4_mapped
        return str(parsed_ip)

    # DNS name — resolve in a thread pool to avoid blocking the event loop.
    # The trailing dot makes the name absolute, so the resolver's search
    # path can never expand it into a private name.
    loop = asyncio.get_running_loop()
    try:
        addrinfos = await loop.run_in_executor(
            None,
            socket.getaddrinfo,
            f"{host}.",
            None,
            socket.AF_UNSPEC,
            socket.SOCK_STREAM,
        )
    except (socket.gaierror, UnicodeError):
        raise BlockedDestinationError(f"Could not resolve hostname: {hostname}")

    if not addrinfos:
        raise BlockedDestinationError(f"Could not resolve hostname: {hostname}")

    addrs = [str(sockaddr[0]) for _, _, _, _, sockaddr in addrinfos]
    for addr in addrs:
        if _is_blocked_ip(addr):
            logger.warning(
                "SSRF blocked: %s resolved to %s (all: %s)",
                hostname,
                addr,
                ",".join(dict.fromkeys(addrs)),
            )
            raise BlockedDestinationError(f"URL target is not permitted: {hostname}")

    # All addresses safe — return the first resolved IP for connection pinning
    return addrs[0]


async def _validate_url_target(url: str | httpx.URL) -> str:
    """Apply the full destination guard to a URL and return the IP to connect to.

    Checks scheme, port and hostname, resolves the hostname once and rejects
    if any resolved IP is blocked. Logs the decision (and, when allowed, the
    resolved address).

    Raises:
        BlockedDestinationError: If the destination is refused.
    """
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        logger.warning("fetch guard: decision=block url=%r reason=invalid URL", url)
        raise BlockedDestinationError("URL is not valid")
    try:
        if parsed.scheme not in ("http", "https"):
            raise BlockedDestinationError("URL must use http or https scheme")
        hostname = parsed.raw_host.decode("ascii")
        if not hostname:
            raise BlockedDestinationError("URL has no hostname")
        _validate_port(parsed.port)
        resolved_ip = await _resolve_and_validate(hostname)
    except BlockedDestinationError as exc:
        logger.warning(
            "fetch guard: decision=block url=%s reason=%s", url_for_log(parsed), exc
        )
        raise
    logger.info(
        "fetch guard: decision=allow url=%s resolved=%s",
        url_for_log(parsed),
        resolved_ip,
    )
    return resolved_ip


def is_url(value: str) -> bool:
    """Check if a string looks like an HTTP(S) URL."""
    return value.startswith("http://") or value.startswith("https://")


def validate_url(url: str) -> str:
    """Validate and normalise an HTTP(S) URL.

    Returns the URL unchanged (after basic validation).

    Raises:
        ValueError: If the URL scheme is not http/https or the URL has no host.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"URL must use http or https scheme: {url}")
    if not parsed.netloc:
        raise ValueError(f"URL has no host: {url}")
    return url


def _normalise_google_sheets_url(url: str) -> str:
    """Convert a Google Sheets URL to its CSV export variant.

    Handles:
    - ``/edit...`` → ``/export?format=csv``
    - ``/pub...`` → ``/export?format=csv``
    - Already has ``/export?format=csv`` → unchanged
    """
    if "docs.google.com/spreadsheets" not in url:
        return url

    # Already an export URL
    if "/export" in url and "format=csv" in url:
        return url

    # /edit, /pub, or bare doc URL → /export?format=csv
    match = re.match(r"(https://docs\.google\.com/spreadsheets/d/[^/]+)", url)
    if match:
        base = match.group(1)
        # Extract gid if present
        gid_match = re.search(r"gid=(\d+)", url)
        if gid_match:
            return f"{base}/export?format=csv&gid={gid_match.group(1)}"
        return f"{base}/export?format=csv"

    return url


class _SSRFSafeTransport(httpx.AsyncBaseTransport):
    """Transport that resolves DNS, validates IPs, and pins connections to safe IPs.

    This is where the destination guard is enforced, for every request
    (including each redirect hop). It eliminates the TOCTOU gap between
    DNS validation and TCP connection by:

    1. Resolving the hostname ourselves via ``getaddrinfo``, exactly once
    2. Validating scheme, port, hostname and every resolved IP
    3. Rewriting the request URL to connect directly to the validated IP
    4. Preserving the original hostname in the ``Host`` header and TLS SNI
       extension so the remote server sees the correct virtual host
    """

    def __init__(self) -> None:
        self._transport = httpx.AsyncHTTPTransport(retries=0)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # Scheme, port, hostname and resolved-address checks; returns the
        # one vetted IP this request is allowed to connect to.
        resolved_ip = await _validate_url_target(request.url)
        hostname = request.url.host.rstrip(".")

        # Pin the URL to the validated IP so the inner transport connects
        # directly without a second (unvalidated) DNS lookup.
        pinned_url = request.url.copy_with(host=resolved_ip)

        # Preserve the original hostname in the Host header.
        # IPv6 addresses must be wrapped in brackets per RFC 7230 §5.4.
        host_header = f"[{hostname}]" if ":" in hostname else hostname
        if request.url.port and request.url.port not in (80, 443):
            host_header = f"{host_header}:{request.url.port}"
        headers = [
            (name, value)
            for name, value in request.headers.items()
            if name.lower() != "host"
        ]
        headers.insert(0, ("host", host_header))

        # Preserve the original hostname for TLS SNI so the server
        # presents the right certificate.
        extensions = dict(request.extensions)
        if request.url.scheme == "https":
            extensions["sni_hostname"] = hostname.encode("idna").decode("ascii")

        pinned_request = httpx.Request(
            method=request.method,
            url=pinned_url,
            headers=headers,
            stream=request.stream,
            extensions=extensions,
        )
        return await self._transport.handle_async_request(pinned_request)

    async def aclose(self) -> None:
        await self._transport.aclose()


def _check_content_type(content_type: str) -> None:
    """Reject responses whose declared media type cannot be tabular data."""
    lowered = content_type.lower()
    media_type = lowered.split(";")[0].strip()
    # Prometheus text exposition is served as "text/plain; version=0.0.4".
    if media_type.startswith(_REJECTED_CONTENT_TYPE_PREFIXES) or (
        media_type == "text/plain" and "version=0.0.4" in lowered
    ):
        raise ValueError(f"Response is not tabular data. Content-Type: {content_type}")


def _check_tabular_body(text: str) -> None:
    """Reject bodies that are clearly not CSV or a JSON array.

    Without this, pandas happily parses an HTML page, a metrics page or a
    JSON error object into a one-column "table".
    """
    head = text[:1024].lstrip("\ufeff \t\r\n")
    if (
        "\x00" in text[:1024]  # binary
        or head.startswith("<")  # HTML / XML
        or head.startswith("{")  # JSON object, e.g. an error page
        or head.startswith(("# HELP ", "# TYPE "))  # metrics exposition
    ):
        raise ValueError("Response is not tabular data (content sniff)")


async def fetch_url_guarded(url: str) -> tuple[bytes, str]:
    """GET a caller-supplied URL through the SSRF guard.

    Use this for every server-side fetch of a URL that a caller controls.
    Redirects are not followed by the HTTP client: each hop (at most
    ``_MAX_REDIRECTS``) is a new request through ``_SSRFSafeTransport``, so
    the full guard applies to it, and each hop's target is logged. The body
    is limited to ``settings.max_fetch_size_bytes``.

    Returns:
        ``(body, content_type)`` of the final response.

    Raises:
        BlockedDestinationError: If the URL or a redirect target is refused.
        ValueError: On a non-tabular content type or an oversized body.
        httpx.HTTPStatusError: On non-2xx responses.
    """
    try:
        current = httpx.URL(url)
    except httpx.InvalidURL:
        raise BlockedDestinationError("URL is not valid")

    async with httpx.AsyncClient(
        transport=_SSRFSafeTransport(),
        follow_redirects=False,
        timeout=60.0,
    ) as client:
        for hop in range(_MAX_REDIRECTS + 1):
            # Stream the response to enforce a size limit before buffering
            async with client.stream("GET", current) as response:
                if response.has_redirect_location:
                    try:
                        target = current.join(response.headers["location"])
                    except httpx.InvalidURL:
                        raise BlockedDestinationError("Redirect target is not valid")
                    logger.info(
                        "fetch redirect: hop=%d status=%d from=%s to=%s",
                        hop + 1,
                        response.status_code,
                        url_for_log(current),
                        url_for_log(target),
                    )
                    current = target
                    continue

                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                _check_content_type(content_type)
                content_length = response.headers.get("content-length")
                if (
                    content_length
                    and int(content_length) > settings.max_fetch_size_bytes
                ):
                    raise ValueError(
                        f"Response too large ({content_length} bytes, "
                        f"limit {settings.max_fetch_size_bytes})"
                    )
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > settings.max_fetch_size_bytes:
                        raise ValueError(
                            f"Response exceeded size limit ({settings.max_fetch_size_bytes} bytes)"
                        )
                    chunks.append(chunk)
                return b"".join(chunks), content_type

    raise ValueError(f"Too many redirects (limit {_MAX_REDIRECTS})")


async def fetch_csv_from_url(url: str) -> pd.DataFrame:
    """Fetch CSV data from a URL and return a DataFrame.

    Automatically normalises Google Sheets URLs to their CSV export endpoint.
    Validates that the URL (and any redirects) do not target internal networks,
    and rejects responses that are not tabular (HTML, metrics, JSON objects).

    Raises:
        ValueError: If the response cannot be parsed as CSV, or URL targets a blocked network.
        httpx.HTTPStatusError: On non-2xx responses.
    """
    url = _normalise_google_sheets_url(url)
    raw_bytes, content_type = await fetch_url_guarded(url)

    text = raw_bytes.decode("utf-8", errors="replace")
    _check_tabular_body(text)

    # A body that opens with "[" is a JSON array, not CSV
    if text.lstrip("\ufeff \t\r\n").startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, list) and data:
                return pd.DataFrame(data)
        except (json.JSONDecodeError, ValueError):
            pass

    try:
        df = pd.read_csv(StringIO(text))
        if df.empty:
            raise ValueError(f"URL returned empty CSV data (headers only): {url}")
        return df
    except ValueError:
        raise
    except Exception:
        pass

    raise ValueError(
        f"Could not parse response from {url} as CSV or JSON. "
        f"Content-Type: {content_type}"
    )


def validate_csv_path(path: str) -> None:
    """Validate that a CSV file exists and is readable.

    Args:
        path: Path to the CSV file

    Raises:
        ValueError: If path is not absolute, doesn't exist, or isn't a CSV file
    """
    p = Path(path)

    if not p.is_absolute():
        raise ValueError(f"Path must be absolute: {path}")

    # Resolve symlinks and /../ to prevent path traversal
    p = p.resolve()

    if not p.exists():
        raise ValueError(f"File does not exist: {path}")

    if not p.is_file():
        raise ValueError(f"Path is not a file: {path}")

    if p.suffix.lower() != ".csv":
        raise ValueError(f"File must be a CSV file: {path}")


def validate_output_path(path: str) -> None:
    """Validate that an output path is valid before processing.

    The path can be either:
    - A directory (must exist)
    - A file path ending in .csv (parent directory must exist)

    Args:
        path: Output path to validate

    Raises:
        ValueError: If path is not absolute or parent directory doesn't exist
    """
    p = Path(path)

    if not p.is_absolute():
        raise ValueError(f"Output path must be absolute: {path}")

    is_csv_file = p.suffix.lower() == ".csv"
    dir_to_check = p.parent if is_csv_file else p

    if not dir_to_check.exists():
        label = "Parent directory" if is_csv_file else "Output directory"
        raise ValueError(f"{label} does not exist: {dir_to_check}")

    if not dir_to_check.is_dir():
        label = "Parent path" if is_csv_file else "Output path"
        raise ValueError(f"{label} is not a directory: {dir_to_check}")


def validate_csv_output_path(path: str) -> None:
    """Validate that an output path is a full CSV file path.

    Unlike validate_output_path, this requires a full file path ending in .csv,
    not a directory.

    Args:
        path: Output path to validate (must be absolute and end in .csv)

    Raises:
        ValueError: If path is not absolute, doesn't end in .csv, or parent doesn't exist
    """
    p = Path(path)

    if not p.is_absolute():
        raise ValueError(f"Output path must be absolute: {path}")

    if p.suffix.lower() != ".csv":
        raise ValueError(f"Output path must end in .csv: {path}")

    if not p.parent.exists():
        raise ValueError(f"Parent directory does not exist: {p.parent}")

    if not p.parent.is_dir():
        raise ValueError(f"Parent path is not a directory: {p.parent}")


def resolve_output_path(output_path: str, input_path: str, prefix: str) -> Path:
    """Resolve the output path, generating a filename if needed.

    Args:
        output_path: The output path (directory or full file path)
        input_path: The input file path (used to generate output filename)
        prefix: Prefix to add to the generated filename (e.g., 'classified', 'ranked')

    Returns:
        Full path to the output file
    """
    out = Path(output_path)

    if out.suffix.lower() == ".csv":
        return out

    input_name = Path(input_path).stem
    return out / f"{prefix}_{input_name}.csv"


def save_result_to_csv(df: pd.DataFrame, path: Path) -> None:
    """Save a DataFrame to CSV.

    Args:
        df: DataFrame to save
        path: Path to save to
    """
    df.to_csv(path, index=False, quoting=csv.QUOTE_ALL)
