"""OAuth flow tests: redirect allow-list, consent, opaque access tokens.

Unit tests for the redirect allow-list, then the full authorization-code flow
driven over HTTP through the real Starlette app (registration, /authorize, the
login page, consent, /token, refresh and an authenticated /mcp call), with
Supabase mocked and a real Redis.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl, ValidationError

from futuresearch_mcp.auth import (
    ACCESS_TOKEN_PREFIX,
    FuturesearchAuthProvider,
    SupabaseTokenResponse,
    SupabaseTokenVerifier,
)
from futuresearch_mcp.config import Settings
from futuresearch_mcp.http_config import (
    _configure_mcp_auth,
    _register_routes,
    _transport_security,
)
from futuresearch_mcp.oauth_redirects import (
    is_allowed_redirect_uri,
    redirect_display_host,
)
from futuresearch_mcp.redis_store import build_key
from tests.conftest import override_settings

CLAUDE_AI_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CLAUDE_COM_CALLBACK = "https://claude.com/api/mcp/auth_callback"
LOOPBACK_CALLBACK = "http://localhost:33418/callback"
BASE_URL = "https://mcp.example.com"  # matches MCP_SERVER_URL in conftest


# ── Redirect allow-list ─────────────────────────────────────────────


class TestRedirectAllowList:
    @pytest.mark.parametrize(
        "uri",
        [
            CLAUDE_AI_CALLBACK,
            CLAUDE_COM_CALLBACK,
            "https://claude.ai:443/api/mcp/auth_callback",
            "https://CLAUDE.AI/api/mcp/auth_callback",
            "http://127.0.0.1:53682/callback",
            "http://localhost:33418/callback",
            "http://[::1]:8080/cb",
            "http://localhost/callback",
            "https://localhost:9999/callback",
        ],
    )
    def test_allowed(self, uri):
        assert is_allowed_redirect_uri(uri)

    @pytest.mark.parametrize(
        "uri",
        [
            "https://evil.example/cb",
            "http://claude.ai/api/mcp/auth_callback",  # not https
            "https://www.claude.ai/api/mcp/auth_callback",  # no subdomains
            "https://claude.ai.evil.example/cb",
            "https://evilclaude.ai/cb",
            "https://claude.ai./cb",
            "https://user@claude.ai/cb",
            "https://claude.ai@evil.example/cb",
            "https://evil.example\\@claude.ai/cb",
            "https://claude.ai:8443/cb",
            "https://claude.ai/cb#frag",
            "https://*.claude.ai/cb",
            "http://localhost.evil.example/cb",
            "http://127.0.0.1.nip.io/cb",
            "http://10.0.0.1:8080/cb",
            "cursor://anysphere.cursor-mcp/oauth/callback",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "ftp://127.0.0.1/cb",
            "https:///cb",
            "not a url",
        ],
    )
    def test_refused(self, uri):
        assert not is_allowed_redirect_uri(uri)

    def test_configured_extra_host(self):
        hosts = frozenset({"claude.ai", "chatgpt.com"})
        assert is_allowed_redirect_uri("https://chatgpt.com/cb", hosts)
        assert not is_allowed_redirect_uri("https://claude.com/cb", hosts)

    def test_setting_normalizes_and_rejects_patterns(self):
        s = Settings(mcp_allowed_redirect_hosts=" Claude.AI , chatgpt.com ,")  # pyright: ignore[reportCallIssue]
        assert s.allowed_redirect_hosts == frozenset({"claude.ai", "chatgpt.com"})
        for bad in (
            "*.claude.ai",
            "https://claude.ai",
            "claude.ai/cb",
            "claude.ai:443",
        ):
            with pytest.raises(ValidationError):
                Settings(mcp_allowed_redirect_hosts=bad)  # pyright: ignore[reportCallIssue]

    def test_display_host(self):
        assert redirect_display_host(CLAUDE_AI_CALLBACK) == "claude.ai"
        assert (
            redirect_display_host("http://[::1]:8080/cb")
            == "[::1]:8080 (an application on this computer)"
        )


# ── Full flow over HTTP ─────────────────────────────────────────────


def _supabase_jwt(sub: str = "user-123") -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": sub,
            "email": "user@example.com",
            "aud": "authenticated",
            "role": "authenticated",
            "iat": now,
            "exp": now + 3600,
        },
        "local-test-secret-that-is-long-enough-for-hs256",
        algorithm="HS256",
    )


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return verifier, challenge


def _looks_like_jwt(token: str) -> bool:
    try:
        jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        return False
    return True


@pytest.fixture
async def oauth_app(fake_redis):
    with override_settings(
        transport="streamable-http",
        upload_secret="x" * 40,
        mcp_allowed_redirect_hosts="claude.ai,claude.com",
    ):
        verifier = SupabaseTokenVerifier(
            BASE_URL.replace("mcp", "supabase"), redis=fake_redis
        )
        provider = FuturesearchAuthProvider(redis=fake_redis, token_verifier=verifier)
        mcp = MCPServer("oauth-test")

        @mcp.tool()
        def ping() -> str:
            return "pong"

        _configure_mcp_auth(mcp, provider, verifier)
        _register_routes(mcp, fake_redis, provider)
        app = mcp.streamable_http_app(
            stateless_http=True, transport_security=_transport_security()
        )
        # The /mcp endpoint needs mcp.session_manager.run(), which has to be
        # entered and exited in the test's own task, so tests that call /mcp
        # enter it themselves (via the stashed attribute).
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
            client.mcp_server = mcp  # pyright: ignore[reportAttributeAccessIssue]
            yield client, provider, verifier, fake_redis
        await provider.aclose()


async def _register(client: httpx.AsyncClient, redirect_uris: list[str]):
    return await client.post(
        "/register",
        json={
            "client_name": "Claude",
            "redirect_uris": redirect_uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )


async def _authorize(client, client_id: str, redirect_uri: str, challenge: str):
    return await client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "client-state",
        },
    )


class TestRegistration:
    @pytest.mark.asyncio
    async def test_disallowed_redirect_refused(self, oauth_app):
        client, *_, redis = oauth_app
        resp = await _register(client, ["https://evil.example/cb"])
        assert resp.status_code == 400
        assert resp.json()["error"] == "invalid_redirect_uri"
        assert not await redis.keys("mcp:client:*")

    @pytest.mark.asyncio
    async def test_one_bad_uri_among_good_ones_refused(self, oauth_app):
        client, *_ = oauth_app
        resp = await _register(client, [CLAUDE_AI_CALLBACK, "https://evil.example/cb"])
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_too_many_redirects_refused(self, oauth_app):
        client, *_ = oauth_app
        uris = [f"http://127.0.0.1:{5000 + i}/cb" for i in range(11)]
        resp = await _register(client, uris)
        assert resp.status_code == 400

    @pytest.mark.parametrize(
        "uri", [CLAUDE_AI_CALLBACK, CLAUDE_COM_CALLBACK, LOOPBACK_CALLBACK]
    )
    @pytest.mark.asyncio
    async def test_allowed_redirect_registers_with_short_ttl(self, oauth_app, uri):
        client, *_, redis = oauth_app
        resp = await _register(client, [uri])
        assert resp.status_code == 201
        client_id = resp.json()["client_id"]
        ttl = await redis.ttl(build_key("client", client_id))
        # Unused registrations expire after a day, not thirty.
        assert 0 < ttl <= 86_400


class TestAuthorizeAllowList:
    @pytest.mark.asyncio
    async def test_preexisting_client_with_bad_redirect_refused_without_redirect(
        self, oauth_app
    ):
        """A client registered before the allow-list cannot use its bad URI."""
        client, *_, redis = oauth_app
        legacy = OAuthClientInformationFull(
            client_id="legacy-client",
            client_name="Claude",
            redirect_uris=[AnyUrl("https://evil.example/cb")],
            token_endpoint_auth_method="none",
        )
        await redis.setex(
            build_key("client", "legacy-client"), 3600, legacy.model_dump_json()
        )
        _, challenge = _pkce()

        resp = await _authorize(
            client, "legacy-client", "https://evil.example/cb", challenge
        )

        assert resp.status_code == 400
        assert "location" not in resp.headers
        assert resp.json()["error"] == "invalid_request"
        assert not await redis.keys("mcp:pending:*")

    @pytest.mark.asyncio
    async def test_unregistered_redirect_refused(self, oauth_app):
        client, *_ = oauth_app
        reg = await _register(client, [CLAUDE_AI_CALLBACK])
        _, challenge = _pkce()
        resp = await _authorize(
            client, reg.json()["client_id"], CLAUDE_COM_CALLBACK, challenge
        )
        assert resp.status_code == 400
        assert "location" not in resp.headers


class TestFullFlow:
    async def _run_to_consent(self, oauth_app, redirect_uri: str):
        client, provider, *_ = oauth_app
        reg = await _register(client, [redirect_uri])
        assert reg.status_code == 201
        client_id = reg.json()["client_id"]
        code_verifier, challenge = _pkce()

        resp = await _authorize(client, client_id, redirect_uri, challenge)
        assert resp.status_code == 302
        start_url = resp.headers["location"]
        assert start_url.startswith(f"{BASE_URL}/auth/start/")
        state = start_url.rsplit("/", 1)[1]

        login = await client.get(urlsplit(start_url).path)
        assert login.status_code == 200
        assert "Connect to FutureSearch" in login.text

        supabase_jwt = _supabase_jwt()
        with (
            patch.object(
                provider,
                "_supabase_token_request",
                new_callable=AsyncMock,
                return_value=SupabaseTokenResponse(
                    access_token=supabase_jwt, refresh_token="supa-refresh-1"
                ),
            ),
            patch.object(
                provider, "_fetch_accounts", new_callable=AsyncMock, return_value=[]
            ),
        ):
            consent = await client.post(
                "/auth/password",
                data={"state": state, "email": "user@example.com", "password": "pw"},
            )
        assert consent.status_code == 200
        match = re.search(r'name="consent_state" value="([^"]+)"', consent.text)
        assert match
        return client_id, code_verifier, supabase_jwt, consent, match.group(1)

    @pytest.mark.parametrize("redirect_uri", [CLAUDE_AI_CALLBACK, LOOPBACK_CALLBACK])
    @pytest.mark.asyncio
    async def test_flow_issues_opaque_tokens(self, oauth_app, redirect_uri):
        client, provider, verifier, redis = oauth_app
        (
            client_id,
            code_verifier,
            supabase_jwt,
            consent,
            consent_state,
        ) = await self._run_to_consent(oauth_app, redirect_uri)

        # Consent names the client and where the browser will be sent.
        assert "<strong>Claude</strong>" in consent.text
        assert f"<strong>{redirect_display_host(redirect_uri)}" in consent.text
        assert not await redis.keys("mcp:authcode:*")

        approved = await client.post(
            "/auth/consent",
            data={"consent_state": consent_state, "decision": "allow"},
        )
        assert approved.status_code == 302
        location = approved.headers["location"]
        assert location.startswith(redirect_uri + "?")
        query = parse_qs(urlsplit(location).query)
        assert query["state"] == ["client-state"]
        code = query["code"][0]

        token_resp = await client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": code_verifier,
            },
        )
        assert token_resp.status_code == 200, token_resp.text
        tokens = token_resp.json()
        access_token = tokens["access_token"]
        assert access_token.startswith(ACCESS_TOKEN_PREFIX)
        assert not _looks_like_jwt(access_token)
        assert not _looks_like_jwt(tokens["refresh_token"])
        assert supabase_jwt not in token_resp.text
        assert "supa-refresh-1" not in token_resp.text
        assert 3500 < tokens["expires_in"] <= 3600

        # The verifier maps the opaque token back to the Supabase session.
        resolved = await verifier.verify_token(access_token)
        assert resolved is not None
        assert resolved.token == supabase_jwt
        assert resolved.client_id == "user-123"

        # A client that has obtained tokens keeps its registration for 30 days.
        assert await redis.ttl(build_key("client", client_id)) > 86_400

        # The opaque token authenticates against /mcp; garbage does not.
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
        headers = {"Accept": "application/json, text/event-stream"}
        async with client.mcp_server.session_manager.run():
            ok = await client.post(
                "/mcp",
                json=init,
                headers={**headers, "Authorization": f"Bearer {access_token}"},
            )
            bad = await client.post(
                "/mcp",
                json=init,
                headers={
                    **headers,
                    "Authorization": f"Bearer {ACCESS_TOKEN_PREFIX}nope",
                },
            )
        assert ok.status_code == 200, ok.text
        assert bad.status_code == 401

        # Refresh also returns only opaque tokens.
        refreshed_jwt = _supabase_jwt()
        with patch.object(
            provider,
            "_refresh_supabase_token",
            new_callable=AsyncMock,
            return_value=SupabaseTokenResponse(
                access_token=refreshed_jwt, refresh_token="supa-refresh-2"
            ),
        ):
            refresh_resp = await client.post(
                "/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": tokens["refresh_token"],
                    "client_id": client_id,
                },
            )
        assert refresh_resp.status_code == 200, refresh_resp.text
        new_tokens = refresh_resp.json()
        assert new_tokens["access_token"].startswith(ACCESS_TOKEN_PREFIX)
        assert new_tokens["access_token"] != access_token
        assert refreshed_jwt not in refresh_resp.text
        assert "supa-refresh-2" not in refresh_resp.text
        resolved = await verifier.verify_token(new_tokens["access_token"])
        assert resolved is not None
        assert resolved.token == refreshed_jwt

        # Nothing in Redis stores a usable token under its own value.
        assert not await redis.exists(f"mcp:access:{access_token}")

    @pytest.mark.asyncio
    async def test_consent_is_required(self, oauth_app):
        """Signing in alone issues no code; a forged approval is refused."""
        client, _, _, redis = oauth_app
        *_, consent_state = await self._run_to_consent(oauth_app, CLAUDE_AI_CALLBACK)
        assert not await redis.keys("mcp:authcode:*")

        forged = await client.post(
            "/auth/consent",
            data={"consent_state": "forged", "decision": "allow"},
        )
        assert forged.status_code == 400
        no_decision = await client.post(
            "/auth/consent", data={"consent_state": consent_state}
        )
        assert no_decision.status_code == 400
        assert not await redis.keys("mcp:authcode:*")

        denied = await client.post(
            "/auth/consent",
            data={"consent_state": consent_state, "decision": "deny"},
        )
        assert denied.status_code == 302
        assert "error=access_denied" in denied.headers["location"]
        assert not await redis.keys("mcp:authcode:*")

    @pytest.mark.asyncio
    async def test_legacy_client_cannot_redeem_or_refresh(self, oauth_app):
        """Tokens bound to a client with a disallowed redirect stop working."""
        client, provider, _, redis = oauth_app
        legacy = OAuthClientInformationFull(
            client_id="legacy-client",
            redirect_uris=[AnyUrl("https://evil.example/cb")],
            token_endpoint_auth_method="none",
            grant_types=["authorization_code", "refresh_token"],
        )
        await redis.setex(
            build_key("client", "legacy-client"), 3600, legacy.model_dump_json()
        )
        await provider._issue_token_response(
            access_token=_supabase_jwt(),
            client_id="legacy-client",
            scopes=[],
            supabase_refresh_token="supa-rt",
        )
        refresh_keys = await redis.keys("mcp:refresh:*")
        assert len(refresh_keys) == 1
        rt = refresh_keys[0].removeprefix("mcp:refresh:")

        resp = await client.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rt,
                "client_id": "legacy-client",
            },
        )
        assert resp.status_code == 400
        assert json.loads(resp.text)["error"] == "invalid_grant"
