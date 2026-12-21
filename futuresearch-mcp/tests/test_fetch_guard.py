"""Tests for the destination guard on server-side URL fetches (SSRF).

No test here opens a socket: DNS is mocked through ``socket.getaddrinfo`` and
the network through an ``httpx.MockTransport`` that stands in for the inner
transport of ``_SSRFSafeTransport``.
"""

import logging
import socket
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx
import pytest
from pydantic import ValidationError

from futuresearch_mcp.config import Settings
from futuresearch_mcp.models import UploadDataInput
from futuresearch_mcp.tools import futuresearch_upload_data
from futuresearch_mcp.utils import (
    BlockedDestinationError,
    _is_blocked_ip,
    _resolve_and_validate,
    _validate_url_target,
    fetch_csv_from_url,
    fetch_url_guarded,
    url_for_log,
)
from tests.conftest import make_test_context, override_settings

PUBLIC_IP = "93.184.216.34"
CSV_BODY = b"name,score\nalice,1\nbob,2\n"


def _addrinfo(*ips: str):
    return [
        (
            socket.AF_INET6 if ":" in ip else socket.AF_INET,
            socket.SOCK_STREAM,
            0,
            "",
            (ip, 0),
        )
        for ip in ips
    ]


@contextmanager
def fake_dns(table: dict[str, list[str]]):
    """Resolve names from *table*; anything else does not exist."""
    calls: list[str] = []

    def _getaddrinfo(host, *_args, **_kwargs):
        calls.append(host)
        ips = table.get(host.rstrip("."))
        if ips is None:
            raise socket.gaierror("Name or service not known")
        return _addrinfo(*ips)

    with patch("futuresearch_mcp.utils.socket.getaddrinfo", side_effect=_getaddrinfo):
        yield calls


@contextmanager
def no_dns():
    """Fail the test if the guard asks the resolver at all."""
    with patch(
        "futuresearch_mcp.utils.socket.getaddrinfo",
        side_effect=AssertionError("resolver must not be consulted"),
    ) as mock:
        yield mock


@contextmanager
def fake_network(handler):
    """Replace the real transport; record every request that would connect."""
    connected: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        connected.append(request)
        return handler(request)

    with patch(
        "futuresearch_mcp.utils.httpx.AsyncHTTPTransport",
        return_value=httpx.MockTransport(_handler),
    ):
        yield connected


def _csv_response(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=CSV_BODY, headers={"content-type": "text/csv"})


class TestBlockedAddresses:
    @pytest.mark.parametrize(
        "addr",
        [
            "127.0.0.1",  # loopback
            "127.255.255.254",
            "::1",
            "169.254.169.254",  # link-local / metadata
            "169.254.0.1",
            "fe80::1",
            "10.0.0.1",  # RFC 1918
            "172.16.0.1",
            "172.31.255.255",
            "192.168.1.1",
            "100.64.0.1",  # CGNAT
            "100.127.255.255",
            "fc00::1",  # unique-local
            "fd12:3456:789a::1",
            "224.0.0.1",  # multicast
            "239.255.255.250",
            "ff02::1",
            "0.0.0.0",  # unspecified
            "::",
            "240.0.0.1",  # reserved
            "255.255.255.255",
            "64:ff9b::7f00:1",  # NAT64 form of 127.0.0.1
            "2002:7f00:1::",  # 6to4 form of 127.0.0.1
            "34.118.224.1",  # default extra deny range
            "34.118.239.255",
            "not-an-ip",
        ],
    )
    def test_blocked(self, addr):
        assert _is_blocked_ip(addr) is True

    @pytest.mark.parametrize(
        "addr",
        [
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "::ffff:10.0.0.1",
            "::ffff:172.16.0.1",
            "::ffff:192.168.1.1",
            "::ffff:100.64.0.1",
            "::ffff:224.0.0.1",
            "::ffff:0.0.0.0",
            "::ffff:240.0.0.1",
            "::ffff:34.118.224.1",
            "::ffff:7f00:1",  # hex spelling of ::ffff:127.0.0.1
        ],
    )
    def test_ipv4_mapped_ipv6_blocked(self, addr):
        assert _is_blocked_ip(addr) is True

    @pytest.mark.parametrize(
        "addr",
        [
            "8.8.8.8",
            PUBLIC_IP,
            "34.118.223.255",  # either side of the default extra range
            "34.118.240.0",
            "2606:4700:4700::1111",
            "::ffff:8.8.8.8",
        ],
    )
    def test_public_allowed(self, addr):
        assert _is_blocked_ip(addr) is False

    def test_extra_deny_list_is_configurable(self):
        assert _is_blocked_ip("8.8.8.8") is False
        with override_settings(
            fetch_blocked_cidrs="34.118.224.0/20, 8.8.8.0/24,2606:4700::/32"
        ):
            assert _is_blocked_ip("8.8.8.8") is True
            assert _is_blocked_ip("::ffff:8.8.8.8") is True
            assert _is_blocked_ip("2606:4700:4700::1111") is True
            assert _is_blocked_ip("34.118.224.1") is True
            assert _is_blocked_ip("1.1.1.1") is False

    def test_extra_deny_list_read_from_environment(self, monkeypatch):
        monkeypatch.setenv("FETCH_BLOCKED_CIDRS", "34.118.224.0/20,198.51.100.0/24")
        assert Settings().fetch_blocked_cidrs == "34.118.224.0/20,198.51.100.0/24"  # pyright: ignore[reportCallIssue]

    def test_default_extra_deny_list(self, monkeypatch):
        monkeypatch.delenv("FETCH_BLOCKED_CIDRS", raising=False)
        assert "34.118.224.0/20" in Settings().fetch_blocked_cidrs  # pyright: ignore[reportCallIssue]

    def test_malformed_extra_deny_list_fails_at_startup(self, monkeypatch):
        monkeypatch.setenv("FETCH_BLOCKED_CIDRS", "34.118.224.0/20,not-a-cidr")
        with pytest.raises(ValidationError):
            Settings()  # pyright: ignore[reportCallIssue]


class TestBlockedHostnames:
    @pytest.mark.parametrize(
        "hostname",
        [
            "localhost",
            "intranet",  # single-label
            "metadata",
            "kubernetes",
            "printer.local",
            "db.internal",
            "metadata.google.internal",
            "api.default.svc.cluster.local",
            "api.default.svc",
            "foo.localhost",
            # trailing dot does not change the answer
            "localhost.",
            "intranet.",
            "metadata.google.internal.",
            "api.default.svc.cluster.local.",
            "api.default.svc.",
            "METADATA.GOOGLE.INTERNAL",
            # malformed
            "",
            ".",
            "example.com..",
            "exa mple.com",
        ],
    )
    async def test_hostname_refused_without_resolving(self, hostname):
        with no_dns() as resolver:
            with pytest.raises(BlockedDestinationError):
                await _resolve_and_validate(hostname)
        resolver.assert_not_called()

    @pytest.mark.parametrize(
        "url",
        [
            "http://2130706433/",  # decimal 127.0.0.1
            "http://017700000001/",  # octal 127.0.0.1
            "http://0x7f000001/",  # hex 127.0.0.1
            "http://0x7f.1/",
            "http://127.1/",
            "http://0177.0.0.1/",
            "http://2852039166/latest/meta-data/",  # decimal 169.254.169.254
        ],
    )
    async def test_numeric_ip_spellings_refused(self, url):
        """Resolvers read these as IPv4 addresses; the guard never asks one."""
        with no_dns() as resolver:
            with pytest.raises(BlockedDestinationError):
                await _validate_url_target(url)
        resolver.assert_not_called()

    @pytest.mark.parametrize(
        "url",
        [
            "http://public@127.0.0.1/",
            "http://example.com@10.0.0.1/",
            "http://example.com:80@169.254.169.254/",
            "http://user:pw@[::1]/",
            "http://example.com\\@127.0.0.1/",
        ],
    )
    async def test_userinfo_does_not_hide_the_real_host(self, url):
        with no_dns():
            with pytest.raises(BlockedDestinationError, match="blocked IP"):
                await _validate_url_target(url)

    @pytest.mark.parametrize(
        "url",
        [
            "ftp://example.com/data.csv",
            "file:///etc/passwd",
            "gopher://example.com/",
            "//example.com/data.csv",
            "http:///data.csv",
        ],
    )
    async def test_only_http_and_https(self, url):
        with no_dns():
            with pytest.raises(BlockedDestinationError):
                await _validate_url_target(url)

    @pytest.mark.parametrize("port", [22, 25, 3000, 4000, 5432, 6379, 8000, 8123, 9090])
    async def test_port_allowlist_kept(self, port):
        with no_dns():
            with pytest.raises(BlockedDestinationError, match="not permitted"):
                await _validate_url_target(f"http://example.com:{port}/")

    async def test_public_name_resolving_to_internal_address(self):
        with fake_dns({"evil.example.com": ["34.118.224.10"]}):
            with pytest.raises(BlockedDestinationError):
                await _validate_url_target("http://evil.example.com/")

    @pytest.mark.parametrize(
        "ips",
        [
            [PUBLIC_IP, "10.0.0.5"],
            ["10.0.0.5", PUBLIC_IP],
            [PUBLIC_IP, "::ffff:127.0.0.1"],
            [PUBLIC_IP, "8.8.8.8", "169.254.169.254"],
            [PUBLIC_IP, "fd00::1"],
        ],
    )
    async def test_mixed_public_and_private_resolution_refused(self, ips):
        """One bad address refuses the name, wherever it is in the answer."""
        with fake_dns({"mixed.example.com": ips}):
            with pytest.raises(BlockedDestinationError):
                await _resolve_and_validate("mixed.example.com")

    async def test_trailing_dot_public_hostname_allowed(self):
        with fake_dns({"example.com": [PUBLIC_IP]}) as calls:
            assert await _resolve_and_validate("example.com.") == PUBLIC_IP
        assert calls == ["example.com."]

    async def test_names_are_resolved_as_absolute(self):
        """The trailing dot keeps the resolver's search path out of it."""
        with fake_dns({"api.example.com": [PUBLIC_IP]}) as calls:
            await _resolve_and_validate("api.example.com")
        assert calls == ["api.example.com."]

    async def test_decision_is_logged_with_resolved_address(self, caplog):
        caplog.set_level(logging.INFO, logger="futuresearch_mcp.utils")
        with fake_dns({"example.com": [PUBLIC_IP], "evil.example.com": ["10.0.0.5"]}):
            await _validate_url_target("https://user:secret@example.com/data.csv?x=1")
            with pytest.raises(BlockedDestinationError):
                await _validate_url_target("http://evil.example.com/")
        text = caplog.text
        assert (
            f"decision=allow url=https://example.com/data.csv?x=1 resolved={PUBLIC_IP}"
            in text
        )
        assert "secret" not in text
        assert "evil.example.com resolved to 10.0.0.5" in text
        assert "decision=block url=http://evil.example.com/" in text


class TestGuardedFetch:
    async def test_public_csv_url_works(self):
        with (
            fake_dns({"example.com": [PUBLIC_IP]}),
            fake_network(_csv_response) as connected,
        ):
            df = await fetch_csv_from_url("https://example.com/data.csv")

        assert list(df.columns) == ["name", "score"]
        assert len(df) == 2
        # Connected to the vetted address, with the name kept for Host and SNI
        assert len(connected) == 1
        assert connected[0].url.host == PUBLIC_IP
        assert connected[0].headers["host"] == "example.com"
        assert connected[0].extensions["sni_hostname"] == b"example.com"

    async def test_public_json_array_url_works(self):
        def handler(_request):
            return httpx.Response(200, json=[{"a": 1}, {"a": 2}])

        with fake_dns({"example.com": [PUBLIC_IP]}), fake_network(handler):
            df = await fetch_csv_from_url("https://example.com/data.json")
        assert df["a"].tolist() == [1, 2]

    async def test_rebinding_connection_uses_the_vetted_address(self):
        """Resolver answers public first, private afterwards.

        The name is resolved once per request and the connection goes to
        that vetted address, so the later answer is never used.
        """
        with (
            patch(
                "futuresearch_mcp.utils.socket.getaddrinfo",
                side_effect=[_addrinfo(PUBLIC_IP), _addrinfo("127.0.0.1")],
            ) as resolver,
            fake_network(_csv_response) as connected,
        ):
            df = await fetch_csv_from_url("http://rebind.example.com/data.csv")

        assert len(df) == 2
        assert resolver.call_count == 1
        assert [r.url.host for r in connected] == [PUBLIC_IP]
        assert connected[0].headers["host"] == "rebind.example.com"

    async def test_rebinding_private_first_is_refused(self):
        with (
            patch(
                "futuresearch_mcp.utils.socket.getaddrinfo",
                side_effect=[_addrinfo("127.0.0.1"), _addrinfo(PUBLIC_IP)],
            ),
            fake_network(_csv_response) as connected,
        ):
            with pytest.raises(BlockedDestinationError):
                await fetch_csv_from_url("http://rebind.example.com/data.csv")
        assert connected == []

    @pytest.mark.parametrize(
        "location",
        [
            "http://127.0.0.1/admin",
            "http://169.254.169.254/computeMetadata/v1/",
            "http://34.118.224.10/metrics",
            "http://[::ffff:10.0.0.1]/",
            "http://api.default.svc.cluster.local/metrics",
            "http://internal.example.com/metrics",  # resolves to 10.0.0.5
            "http://example.com:6379/",
            "ftp://example.com/data.csv",
            "//2130706433/",
        ],
    )
    async def test_redirect_from_public_to_internal_refused(self, location):
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["host"] == "example.com", "internal hop connected"
            return httpx.Response(302, headers={"location": location})

        with (
            fake_dns(
                {"example.com": [PUBLIC_IP], "internal.example.com": ["10.0.0.5"]}
            ),
            fake_network(handler) as connected,
        ):
            with pytest.raises(BlockedDestinationError):
                await fetch_csv_from_url("https://example.com/redir")

        # Only the first, public hop ever reached the network
        assert len(connected) == 1

    async def test_redirect_hops_are_guarded_and_logged(self, caplog):
        caplog.set_level(logging.INFO, logger="futuresearch_mcp.utils")

        def handler(request: httpx.Request) -> httpx.Response:
            if request.headers["host"] == "example.com":
                return httpx.Response(
                    301, headers={"location": "https://cdn.example.net/files/data.csv"}
                )
            if request.url.path == "/files/data.csv":
                return httpx.Response(307, headers={"location": "/app/data.csv"})
            return _csv_response(request)

        with (
            fake_dns(
                {"example.com": [PUBLIC_IP], "cdn.example.net": ["8.8.8.8"]}
            ) as dns,
            fake_network(handler) as connected,
        ):
            df = await fetch_csv_from_url("https://example.com/data")

        assert len(df) == 2
        # A relative Location is joined to the current URL
        assert [(r.url.host, r.url.path) for r in connected] == [
            (PUBLIC_IP, "/data"),
            ("8.8.8.8", "/files/data.csv"),
            ("8.8.8.8", "/app/data.csv"),
        ]
        assert dns == ["example.com.", "cdn.example.net.", "cdn.example.net."]
        assert (
            "fetch redirect: hop=1 status=301 from=https://example.com/data "
            "to=https://cdn.example.net/files/data.csv" in caplog.text
        )
        assert "to=https://cdn.example.net/app/data.csv" in caplog.text

    async def test_redirect_limit(self):
        def handler(request: httpx.Request) -> httpx.Response:
            n = int(request.url.path.rsplit("/", 1)[-1])
            return httpx.Response(302, headers={"location": f"/hop/{n + 1}"})

        with (
            fake_dns({"example.com": [PUBLIC_IP]}),
            fake_network(handler) as connected,
        ):
            with pytest.raises(ValueError, match="Too many redirects"):
                await fetch_url_guarded("https://example.com/hop/0")
        assert len(connected) == 6  # the first request plus five redirects

    @pytest.mark.parametrize(
        ("content_type", "body"),
        [
            (
                "text/html; charset=utf-8",
                b"<!doctype html><html><body>a,b</body></html>",
            ),
            ("application/xhtml+xml", b"<html/>"),
            ("application/xml", b"<?xml version='1.0'?><a/>"),
            ("image/png", b"\x89PNG\r\n"),
            (
                "text/plain; version=0.0.4; charset=utf-8",
                b"# HELP up 1 if up\n# TYPE up gauge\nup 1\n",
            ),
            ("application/openmetrics-text", b"# TYPE up gauge\nup 1\n"),
            # Declared as something harmless: caught by the sniff
            ("text/plain", b"# HELP up 1 if up\n# TYPE up gauge\nup 1\n"),
            ("text/plain", b"\n  <html><head><title>Sign in</title></head></html>"),
            ("text/csv", b"<!DOCTYPE html>\n<html>a,b\n1,2</html>"),
            ("application/json", b'{"error": "not found", "detail": "x,y"}'),
            ("", b'{"detail":"Not Found"}'),
            ("application/octet-stream", b"PK\x03\x04\x00\x00,\n1,2\n"),
        ],
    )
    async def test_non_tabular_content_rejected(self, content_type, body):
        def handler(_request):
            headers = {"content-type": content_type} if content_type else {}
            return httpx.Response(200, content=body, headers=headers)

        with fake_dns({"example.com": [PUBLIC_IP]}), fake_network(handler):
            with pytest.raises(ValueError, match="not tabular"):
                await fetch_csv_from_url("https://example.com/page")

    @pytest.mark.parametrize(
        "content_type",
        ["text/csv", "text/plain", "application/octet-stream", "application/csv", ""],
    )
    async def test_csv_served_with_common_content_types(self, content_type):
        def handler(_request):
            headers = {"content-type": content_type} if content_type else {}
            return httpx.Response(200, content=CSV_BODY, headers=headers)

        with fake_dns({"example.com": [PUBLIC_IP]}), fake_network(handler):
            df = await fetch_csv_from_url("https://example.com/data.csv")
        assert len(df) == 2

    async def test_size_limit_kept(self):
        def handler(_request):
            return httpx.Response(
                200,
                content=b"a,b\n" + b"1,2\n" * 100,
                headers={"content-type": "text/csv"},
            )

        with (
            override_settings(max_fetch_size_bytes=64),
            fake_dns({"example.com": [PUBLIC_IP]}),
            fake_network(handler),
        ):
            with pytest.raises(ValueError, match=r"too large|size limit"):
                await fetch_csv_from_url("https://example.com/big.csv")


class TestUploadToolWithGuard:
    """The tool's answer to a refused fetch stays one fixed string."""

    @pytest.mark.parametrize(
        "source",
        [
            "http://127.0.0.1/",
            "http://169.254.169.254/computeMetadata/v1/",
            "http://34.118.224.1/metrics",
            "http://api.default.svc.cluster.local/metrics",
            "http://internal.example.com/metrics",
            "https://example.com/redir",
        ],
    )
    async def test_refusal_returns_generic_error(self, source, caplog):
        caplog.set_level(logging.INFO)

        def handler(_request):
            return httpx.Response(302, headers={"location": "http://10.0.0.5/secret"})

        ctx = make_test_context(MagicMock())
        with (
            patch("futuresearch_mcp.tools._get_client", return_value=MagicMock()),
            fake_dns(
                {"example.com": [PUBLIC_IP], "internal.example.com": ["10.0.0.5"]}
            ),
            fake_network(handler),
        ):
            result = await futuresearch_upload_data(UploadDataInput(source=source), ctx)

        assert [r.text for r in result] == ["Unexpected error uploading data."]
        assert "fetch refused" in caplog.text

    async def test_upstream_text_is_not_echoed(self):
        def handler(_request):
            return httpx.Response(
                200,
                content=b"<html>internal secret</html>",
                headers={"content-type": "text/html"},
            )

        ctx = make_test_context(MagicMock())
        with (
            patch("futuresearch_mcp.tools._get_client", return_value=MagicMock()),
            fake_dns({"example.com": [PUBLIC_IP]}),
            fake_network(handler),
        ):
            result = await futuresearch_upload_data(
                UploadDataInput(source="https://example.com/page"), ctx
            )
        assert [r.text for r in result] == ["Unexpected error uploading data."]

    async def test_full_source_url_logged_without_userinfo(self, caplog):
        caplog.set_level(logging.INFO, logger="futuresearch_mcp.tools")
        long_path = "a" * 300
        source = f"http://user:hunter2@127.0.0.1/{long_path}?u=http://10.0.0.5/x"
        ctx = make_test_context(MagicMock())
        with patch("futuresearch_mcp.tools._get_client", return_value=MagicMock()):
            await futuresearch_upload_data(UploadDataInput(source=source), ctx)
        assert f"source=http://127.0.0.1/{long_path}?u=http://10.0.0.5/x" in caplog.text
        assert "hunter2" not in caplog.text


class TestUrlForLog:
    def test_strips_userinfo(self):
        assert (
            url_for_log("https://user:pw@example.com:8443/a?b=c")
            == "https://example.com:8443/a?b=c"
        )

    def test_keeps_plain_url(self):
        assert url_for_log("https://example.com/a?b=c") == "https://example.com/a?b=c"

    def test_escapes_control_characters(self):
        assert "\n" not in url_for_log("http://example.com/a\nINFO forged log line")
