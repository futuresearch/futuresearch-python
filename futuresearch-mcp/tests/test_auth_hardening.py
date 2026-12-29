"""Hardening of the unauthenticated OAuth endpoints.

Covers what the 2026-12-25 probing exercised: password guessing on
/auth/password, floods and junk bodies on /register, forged codes and states
on /auth/callback, and which address the server takes as "the client".

Driven over HTTP through the real Starlette app with the production
middleware stack, Supabase mocked and a real Redis.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

import httpx
import pytest
from mcp.server.mcpserver import MCPServer
from starlette.requests import Request

from futuresearch_mcp.auth import (
    FuturesearchAuthProvider,
    SupabaseTokenResponse,
    SupabaseTokenVerifier,
)
from futuresearch_mcp.http_config import (
    _configure_mcp_auth,
    _register_routes,
    _transport_security,
    _wrap_http_app,
)
from futuresearch_mcp.middleware import get_client_ip
from tests.conftest import override_settings
from tests.test_oauth_flow import (
    BASE_URL,
    CLAUDE_AI_CALLBACK,
    _authorize,
    _pkce,
    _register,
    _supabase_jwt,
)

STATE_COOKIE = "__Host-mcp_auth_state"
VALID_METADATA = {
    "client_name": "Claude",
    "redirect_uris": [CLAUDE_AI_CALLBACK],
    "grant_types": ["authorization_code", "refresh_token"],
    "response_types": ["code"],
    "token_endpoint_auth_method": "none",
}


@pytest.fixture
async def hardened_app(fake_redis):
    """The OAuth app behind the same middleware stack as production."""
    with override_settings(
        transport="streamable-http",
        upload_secret="x" * 40,
        mcp_allowed_redirect_hosts="claude.ai,claude.com",
        rate_limit_enabled=False,
        # Out of the way: these tests are about the limits added on top.
        registration_rate_limit=10_000,
    ):
        verifier = SupabaseTokenVerifier(
            BASE_URL.replace("mcp", "supabase"), redis=fake_redis
        )
        provider = FuturesearchAuthProvider(redis=fake_redis, token_verifier=verifier)
        mcp = MCPServer("hardening-test")
        _configure_mcp_auth(mcp, provider, verifier)
        _register_routes(mcp, fake_redis, provider)
        _wrap_http_app(mcp, fake_redis, _transport_security())
        # raise_app_exceptions=False: an unhandled error must show up as the
        # 500 a real client would get, so the tests can assert there is none.
        transport = httpx.ASGITransport(
            app=mcp.streamable_http_app(), raise_app_exceptions=False
        )
        async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
            yield client, provider, fake_redis
        await provider.aclose()


async def _login_state(client: httpx.AsyncClient) -> str:
    """Register, authorize and open the login page; return the pending state."""
    reg = await _register(client, [CLAUDE_AI_CALLBACK])
    assert reg.status_code == 201, reg.text
    _, challenge = _pkce()
    resp = await _authorize(
        client, reg.json()["client_id"], CLAUDE_AI_CALLBACK, challenge
    )
    assert resp.status_code == 302
    start_path = urlsplit(resp.headers["location"]).path
    assert (await client.get(start_path)).status_code == 200
    return start_path.rsplit("/", 1)[1]


def _supabase_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://test.supabase.co/auth/v1/token")
    return httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(status, request=request)
    )


def _wrong_password(provider):
    return patch.object(
        provider,
        "_supabase_token_request",
        new_callable=AsyncMock,
        side_effect=_supabase_error(400),
    )


def _good_password(provider):
    return patch.object(
        provider,
        "_supabase_token_request",
        new_callable=AsyncMock,
        return_value=SupabaseTokenResponse(
            access_token=_supabase_jwt(), refresh_token="supa-refresh"
        ),
    )


async def _post_password(client, state, email, ip="203.0.113.7", password="guess"):
    return await client.post(
        "/auth/password",
        data={"state": state, "email": email, "password": password},
        headers={"X-Real-Ip": ip},
    )


# ── Client IP ───────────────────────────────────────────────────────


def _request(peer: str | None, headers: dict[str, str]) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            "client": (peer, 4321) if peer else None,
        }
    )


class TestClientIp:
    """Behind Traefik the client is what Traefik wrote, never what the client sent."""

    @pytest.mark.parametrize(
        "peer", ["10.184.3.17", "127.0.0.1", "192.168.1.4", "::1", "::ffff:10.0.0.9"]
    )
    def test_private_peer_real_ip_header_used(self, peer):
        request = _request(
            peer, {"X-Real-Ip": "203.0.113.7", "X-Forwarded-For": "203.0.113.7"}
        )
        assert get_client_ip(request) == "203.0.113.7"

    @pytest.mark.parametrize(
        "header",
        ["CF-Connecting-IP", "True-Client-IP", "X-Client-IP", "Forwarded", "X_Real_Ip"],
    )
    def test_spoofed_client_header_ignored(self, header):
        """Traefik passes unknown headers through; they must not be believed."""
        request = _request(
            "10.184.3.17",
            {
                header: "198.51.100.66",
                "X-Real-Ip": "203.0.113.7",
                "X-Forwarded-For": "203.0.113.7",
            },
        )
        assert get_client_ip(request) == "203.0.113.7"

    def test_spoofed_cf_header_alone_falls_back_to_the_peer(self):
        request = _request("10.184.3.17", {"CF-Connecting-IP": "198.51.100.66"})
        assert get_client_ip(request) == "10.184.3.17"

    def test_spoofed_leftmost_forwarded_hop_ignored(self):
        """Only the entry the proxy appended (the last one) counts."""
        request = _request(
            "10.184.3.17",
            {"X-Forwarded-For": "198.51.100.66, 198.51.100.67, 203.0.113.7"},
        )
        assert get_client_ip(request) == "203.0.113.7"

    def test_real_ip_header_wins_over_forwarded_for(self):
        request = _request(
            "10.184.3.17",
            {"X-Real-Ip": "203.0.113.7", "X-Forwarded-For": "198.51.100.66, 10.0.0.1"},
        )
        assert get_client_ip(request) == "203.0.113.7"

    def test_private_peer_without_headers_is_the_peer(self):
        assert get_client_ip(_request("10.184.3.17", {})) == "10.184.3.17"

    @pytest.mark.parametrize("peer", ["8.8.8.8", "2001:4860:4860::8888", "testclient"])
    def test_public_peer_headers_ignored(self, peer):
        request = _request(
            peer,
            {
                "X-Real-Ip": "203.0.113.7",
                "X-Forwarded-For": "198.51.100.1",
                "CF-Connecting-IP": "198.51.100.66",
            },
        )
        assert get_client_ip(request) == peer

    @pytest.mark.parametrize(
        "junk", ["<script>", "not-an-ip", "", "1.2.3.4.5", "1.2.3.4, 5.6.7.8"]
    )
    def test_non_ip_real_ip_header_falls_through_to_forwarded_for(self, junk):
        request = _request(
            "10.184.3.17", {"X-Real-Ip": junk, "X-Forwarded-For": "203.0.113.7"}
        )
        assert get_client_ip(request) == "203.0.113.7"

    @pytest.mark.parametrize("junk", ["<script>", "not-an-ip", "", "1.2.3.4,"])
    def test_non_ip_values_everywhere_fall_back_to_the_peer(self, junk):
        request = _request("10.184.3.17", {"X-Real-Ip": junk, "X-Forwarded-For": junk})
        assert get_client_ip(request) == "10.184.3.17"

    def test_setting_off_restores_peer_only(self):
        request = _request("10.184.3.17", {"X-Real-Ip": "203.0.113.7"})
        with override_settings(trust_private_proxy_peers=False):
            assert get_client_ip(request) == "10.184.3.17"

    def test_cf_header_read_only_through_the_explicit_setting(self):
        request = _request(
            "8.8.8.8", {"CF-Connecting-IP": "203.0.113.9", "X-Real-Ip": "203.0.113.7"}
        )
        with override_settings(
            trust_proxy_headers=True, trusted_ip_header="CF-Connecting-IP"
        ):
            assert get_client_ip(request) == "203.0.113.9"

    def test_no_peer(self):
        assert get_client_ip(_request(None, {"X-Real-Ip": "1.2.3.4"})) is None

    @pytest.mark.asyncio
    async def test_request_log_names_client_and_peer(self, hardened_app, caplog):
        client, *_ = hardened_app
        with caplog.at_level(logging.INFO, logger="futuresearch_mcp.http_config"):
            await client.get(
                "/auth/start/nope",
                headers={
                    "X-Real-Ip": "203.0.113.7",
                    "CF-Connecting-IP": "198.51.100.66",
                },
            )
        lines = [r.getMessage() for r in caplog.records if "HTTP GET" in r.message]
        assert len(lines) == 1
        assert "/auth/start/nope -> 400" in lines[0]
        # httpx's ASGI transport connects from 127.0.0.1, a private peer.
        assert "ip=203.0.113.7 peer=127.0.0.1 user=anon" in lines[0]


# ── /auth/password ──────────────────────────────────────────────────


class TestPasswordRateLimit:
    @pytest.mark.asyncio
    async def test_per_email_limit_across_ips(self, hardened_app):
        """The same address guessed from rotating IPs is stopped after N."""
        client, provider, _ = hardened_app
        state = await _login_state(client)
        with (
            override_settings(password_rate_limit_per_email=3),
            _wrong_password(provider) as supabase,
        ):
            for i in range(3):
                resp = await _post_password(
                    client, state, "Victim@example.com", ip=f"203.0.113.{i}"
                )
                assert resp.status_code == 401
            # Case and a new IP do not get a fresh budget.
            blocked = await _post_password(
                client, state, "victim@EXAMPLE.com", ip="203.0.113.99"
            )
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) >= 1
            assert "Too many sign-in attempts" in blocked.text
            # The login page is still usable (provider buttons, same state).
            assert f"/auth/start/{state}/google" in blocked.text
            assert supabase.await_count == 3

            # Another address is unaffected.
            other = await _post_password(client, state, "other@example.com")
            assert other.status_code == 401

    @pytest.mark.asyncio
    async def test_per_ip_limit_across_emails(self, hardened_app):
        """One IP spraying many addresses is stopped after N."""
        client, provider, _ = hardened_app
        state = await _login_state(client)
        with (
            override_settings(password_rate_limit_per_ip=4),
            _wrong_password(provider) as supabase,
        ):
            for i in range(4):
                resp = await _post_password(client, state, f"user{i}@example.com")
                assert resp.status_code == 401
            blocked = await _post_password(client, state, "user99@example.com")
            assert blocked.status_code == 429
            assert supabase.await_count == 4

            # A different client is unaffected.
            other = await _post_password(
                client, state, "user99@example.com", ip="198.51.100.20"
            )
            assert other.status_code == 401

    @pytest.mark.asyncio
    async def test_spoofed_headers_do_not_buy_a_fresh_ip_budget(self, hardened_app):
        """Rotating CF-Connecting-IP and the left X-Forwarded-For hop changes nothing."""
        client, provider, _ = hardened_app
        state = await _login_state(client)

        async def attempt(i: int):
            return await client.post(
                "/auth/password",
                data={
                    "state": state,
                    "email": f"user{i}@example.com",
                    "password": "guess",
                },
                headers={
                    "CF-Connecting-IP": f"198.51.100.{i}",
                    "True-Client-IP": f"198.51.100.{i}",
                    # What Traefik forwards: its own view of the peer, last.
                    "X-Forwarded-For": f"198.51.100.{i}, 203.0.113.7",
                },
            )

        with (
            override_settings(password_rate_limit_per_ip=3),
            _wrong_password(provider) as supabase,
        ):
            codes = [(await attempt(i)).status_code for i in range(5)]
        assert codes == [401, 401, 401, 429, 429]
        assert supabase.await_count == 3

    @pytest.mark.asyncio
    async def test_blocked_ip_does_not_burn_the_email_or_global_budget(
        self, hardened_app
    ):
        client, provider, redis = hardened_app
        state = await _login_state(client)
        with (
            override_settings(password_rate_limit_per_ip=1),
            _wrong_password(provider),
        ):
            await _post_password(client, state, "a@example.com")
            for _ in range(5):
                resp = await _post_password(client, state, "victim@example.com")
                assert resp.status_code == 429
        assert not [
            k
            for k in await redis.keys("mcp:ratelimit:password-email:*")
            if await redis.get(k) != "1"
        ]
        (global_key,) = await redis.keys("mcp:ratelimit:password-global:*")
        assert await redis.get(global_key) == "1"

    @pytest.mark.asyncio
    async def test_global_ceiling(self, hardened_app):
        """Rotating both IP and email still hits a ceiling."""
        client, provider, _ = hardened_app
        state = await _login_state(client)
        with (
            override_settings(password_rate_limit_global=5),
            _wrong_password(provider) as supabase,
        ):
            for i in range(5):
                resp = await _post_password(
                    client, state, f"user{i}@example.com", ip=f"203.0.113.{i}"
                )
                assert resp.status_code == 401
            blocked = await _post_password(
                client, state, "fresh@example.com", ip="198.51.100.77"
            )
            assert blocked.status_code == 429
            assert supabase.await_count == 5

    @pytest.mark.asyncio
    async def test_default_limits_block_the_sixth_guess_and_keep_no_email_in_redis(
        self, hardened_app
    ):
        client, provider, redis = hardened_app
        state = await _login_state(client)
        with _wrong_password(provider):
            codes = [
                (await _post_password(client, state, "victim@example.com")).status_code
                for _ in range(6)
            ]
        assert codes == [401] * 5 + [429]
        keys = await redis.keys("mcp:ratelimit:password-*")
        assert keys and not [k for k in keys if "victim" in k]
        for key in keys:
            assert 0 < await redis.ttl(key) <= 900

    @pytest.mark.asyncio
    async def test_correct_password_still_refused_while_limited(self, hardened_app):
        """A limited attacker does not learn that a later guess was right."""
        client, provider, _ = hardened_app
        state = await _login_state(client)
        with override_settings(password_rate_limit_per_email=1):
            with _wrong_password(provider):
                await _post_password(client, state, "victim@example.com")
            with _good_password(provider) as supabase:
                resp = await _post_password(client, state, "victim@example.com")
            assert resp.status_code == 429
            supabase.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_normal_login_unaffected(self, hardened_app):
        client, provider, _ = hardened_app
        state = await _login_state(client)
        with (
            _good_password(provider),
            patch.object(
                provider, "_fetch_accounts", new_callable=AsyncMock, return_value=[]
            ),
        ):
            resp = await _post_password(client, state, "user@example.com")
        assert resp.status_code == 200
        assert 'name="consent_state"' in resp.text

    @pytest.mark.asyncio
    async def test_requests_without_a_valid_state_are_not_counted(self, hardened_app):
        client, _, redis = hardened_app
        resp = await _post_password(client, "bogus-state", "victim@example.com")
        assert resp.status_code == 400
        assert not await redis.keys("mcp:ratelimit:password-*")

    @pytest.mark.parametrize(
        "body",
        [
            b"\xff\xfe\xfd",
            b"state=%FF&email=%FF&password=%FF",
            b"state=x&email=" + b"a" * 5000 + b"@example.com&password=p",
            b"state=x&email=a@example.com&password=" + b"p" * 5000,
            b"state=" + b"s" * 5000 + b"&email=a@example.com&password=p",
        ],
    )
    @pytest.mark.asyncio
    async def test_junk_form_is_a_400(self, hardened_app, body):
        client, *_ = hardened_app
        resp = await client.post(
            "/auth/password",
            content=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 400


# ── POST /register ──────────────────────────────────────────────────


class TestRegistrationGuard:
    @pytest.mark.parametrize(
        "body",
        [
            b"",
            b"not json",
            b"{",
            b"\xff\xfe\x00junk",
            b"[]",
            b'"a string"',
            b"null",
            b"123",
            b"[" * 100_000,
            b"redirect_uris=https://claude.ai/api/mcp/auth_callback",
        ],
    )
    @pytest.mark.asyncio
    async def test_body_that_is_not_a_json_object_is_400(self, hardened_app, body):
        client, _, redis = hardened_app
        with override_settings(dcr_max_body_bytes=200_000):
            resp = await client.post(
                "/register", content=body, headers={"Content-Type": "application/json"}
            )
        assert resp.status_code == 400
        assert resp.json()["error"] == "invalid_client_metadata"
        assert not await redis.keys("mcp:client:*")

    @pytest.mark.asyncio
    async def test_json_object_with_bad_metadata_still_answered_by_the_sdk(
        self, hardened_app
    ):
        client, *_ = hardened_app
        resp = await client.post("/register", json={"redirect_uris": "nope"})
        assert resp.status_code == 400
        assert resp.json()["error"] == "invalid_client_metadata"
        # The SDK's message, which names the field.
        assert "redirect_uris" in resp.json()["error_description"]

    @pytest.mark.asyncio
    async def test_valid_registration_passes_through_unchanged(self, hardened_app):
        client, _, redis = hardened_app
        resp = await client.post("/register", json=VALID_METADATA)
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["client_name"] == "Claude"
        assert body["redirect_uris"] == [CLAUDE_AI_CALLBACK]
        assert await redis.exists(f"mcp:client:{body['client_id']}")

    @pytest.mark.asyncio
    async def test_oversized_body_refused(self, hardened_app):
        client, *_ = hardened_app
        metadata = {**VALID_METADATA, "client_uri": "https://x.example/" + "a" * 70_000}
        resp = await client.post("/register", json=metadata)
        assert resp.status_code == 413
        assert resp.json()["error"] == "invalid_client_metadata"

    @pytest.mark.asyncio
    async def test_per_ip_limit(self, hardened_app):
        client, _, redis = hardened_app
        headers = {"X-Real-Ip": "203.0.113.7"}
        with override_settings(dcr_rate_limit_per_ip=3):
            for _ in range(3):
                resp = await client.post(
                    "/register", json=VALID_METADATA, headers=headers
                )
                assert resp.status_code == 201
            # Junk counts toward the limit as well.
            blocked = await client.post(
                "/register", json=VALID_METADATA, headers=headers
            )
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) >= 1
            assert blocked.json()["error"] == "too_many_requests"
            assert len(await redis.keys("mcp:client:*")) == 3

            other = await client.post(
                "/register",
                json=VALID_METADATA,
                headers={"X-Real-Ip": "198.51.100.20"},
            )
            assert other.status_code == 201

    @pytest.mark.asyncio
    async def test_malformed_requests_count_toward_the_limit(self, hardened_app):
        client, *_ = hardened_app
        headers = {"X-Real-Ip": "203.0.113.7"}
        with override_settings(dcr_rate_limit_per_ip=2):
            for _ in range(2):
                resp = await client.post("/register", content=b"junk", headers=headers)
                assert resp.status_code == 400
            resp = await client.post("/register", json=VALID_METADATA, headers=headers)
            assert resp.status_code == 429

    @pytest.mark.asyncio
    async def test_global_ceiling(self, hardened_app):
        client, _, redis = hardened_app
        with override_settings(dcr_rate_limit_global=4):
            for i in range(4):
                resp = await client.post(
                    "/register",
                    json=VALID_METADATA,
                    headers={"X-Real-Ip": f"203.0.113.{i}"},
                )
                assert resp.status_code == 201
            blocked = await client.post(
                "/register",
                json=VALID_METADATA,
                headers={"X-Real-Ip": "198.51.100.77"},
            )
            assert blocked.status_code == 429
            assert len(await redis.keys("mcp:client:*")) == 4

    @pytest.mark.asyncio
    async def test_other_routes_and_methods_untouched(self, hardened_app):
        client, _, redis = hardened_app
        with override_settings(dcr_rate_limit_per_ip=1, dcr_rate_limit_global=1):
            for _ in range(3):
                meta = await client.get("/.well-known/oauth-authorization-server")
                assert meta.status_code == 200
                preflight = await client.options(
                    "/register",
                    headers={
                        "Origin": "https://inspector.example",
                        "Access-Control-Request-Method": "POST",
                    },
                )
                assert preflight.status_code == 200
        assert not await redis.keys("mcp:ratelimit:dcr-*")


# ── /auth/callback and forged state ─────────────────────────────────


class TestCallbackBadInput:
    async def _provider_started(self, client) -> str:
        """Run up to the redirect to the identity provider; cookie is set."""
        state = await _login_state(client)
        resp = await client.get(f"/auth/start/{state}/google")
        assert resp.status_code == 302
        assert STATE_COOKIE in resp.headers["set-cookie"]
        client.cookies.set(STATE_COOKIE, state)
        return state

    @pytest.mark.parametrize(
        "code", ["abc", "<script>alert(1)</script>", "{{7*7}}", '"onmouseover="x']
    )
    @pytest.mark.asyncio
    async def test_code_refused_by_supabase_is_400_with_login_page(
        self, hardened_app, code, caplog
    ):
        client, provider, _ = hardened_app
        state = await self._provider_started(client)
        with (
            caplog.at_level(logging.INFO, logger="futuresearch_mcp.auth"),
            patch.object(
                provider,
                "_supabase_token_request",
                new_callable=AsyncMock,
                side_effect=_supabase_error(404),
            ),
        ):
            resp = await client.get("/auth/callback", params={"code": code})
        assert resp.status_code == 400
        assert "Sign-in could not be completed" in resp.text
        assert "Connect to FutureSearch" in resp.text
        # The code is never reflected into the page.
        assert code not in resp.text
        # Client input: nothing at ERROR (that is what reaches Sentry).
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

        # The page shown is usable: the same state still signs in.
        with (
            _good_password(provider),
            patch.object(
                provider, "_fetch_accounts", new_callable=AsyncMock, return_value=[]
            ),
        ):
            retry = await _post_password(client, state, "user@example.com")
        assert retry.status_code == 200
        assert 'name="consent_state"' in retry.text

    @pytest.mark.parametrize(
        "failure",
        [_supabase_error(503), httpx.ConnectError("down"), ValueError("bad body")],
    )
    @pytest.mark.asyncio
    async def test_upstream_failure_is_502_not_500(self, hardened_app, failure):
        client, provider, _ = hardened_app
        await self._provider_started(client)
        with patch.object(
            provider,
            "_supabase_token_request",
            new_callable=AsyncMock,
            side_effect=failure,
        ):
            resp = await client.get("/auth/callback", params={"code": "abc"})
        assert resp.status_code == 502

    @pytest.mark.parametrize(
        "cookie",
        [
            None,
            "abc",
            "<script>alert(1)</script>",
            "{{7*7}}",
            "../../etc/passwd",
            "x" * 5000,
        ],
    )
    @pytest.mark.asyncio
    async def test_bogus_state_cookie_is_400(self, hardened_app, cookie):
        client, provider, _ = hardened_app
        headers = {"Cookie": f"{STATE_COOKIE}={cookie}"} if cookie else {}
        with patch.object(
            provider, "_supabase_token_request", new_callable=AsyncMock
        ) as supabase:
            resp = await client.get(
                "/auth/callback", params={"code": "abc"}, headers=headers
            )
        assert resp.status_code == 400
        supabase.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_or_oversized_code_is_400(self, hardened_app):
        client, *_ = hardened_app
        await self._provider_started(client)
        assert (await client.get("/auth/callback")).status_code == 400
        resp = await client.get("/auth/callback", params={"code": "c" * 5000})
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_unreadable_pending_entry_is_400(self, hardened_app):
        """A state whose stored value cannot be decrypted is refused, not a 500."""
        client, _, redis = hardened_app
        await redis.setex("mcp:pending:stale", 60, "not-a-fernet-token")
        resp = await client.get("/auth/start/stale")
        assert resp.status_code == 400

    @pytest.mark.parametrize(
        "path",
        [
            "/auth/start/nope",
            "/auth/start/nope/google",
            "/auth/start/nope/evil",
            "/auth/start/%3Cscript%3E/google",
            "/auth/start/nope/google/extra",
            "/auth/start/nope/google//evil.example",
            "/auth/start/nope/..%2f..%2fetc%2fpasswd",
            "/auth/start/" + "s" * 5000,
            "/auth/start/%00/google",
        ],
    )
    @pytest.mark.asyncio
    async def test_bogus_start_paths_are_client_errors(self, hardened_app, path):
        client, *_ = hardened_app
        resp = await client.get(path)
        assert resp.status_code in (400, 404)
        assert "location" not in resp.headers

    @pytest.mark.parametrize("body", [b"\xff\xfe", b"consent_state=%FF&decision=allow"])
    @pytest.mark.asyncio
    async def test_junk_consent_form_is_400(self, hardened_app, body):
        client, *_ = hardened_app
        resp = await client.post(
            "/auth/consent",
            content=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 400
