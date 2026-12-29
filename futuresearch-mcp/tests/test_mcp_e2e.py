"""End-to-end MCP protocol tests using the SDK client.

Tests the full JSON-RPC → MCPServer tool dispatch → tool function → response
pipeline, exactly as a real MCP client would experience it. Uses the MCP SDK's
in-memory transport for fast, reliable in-process testing.

Two tiers:
- TestMcpProtocol: always runs, mocked SDK (fast, CI-safe)
- TestMcpE2ERealApi: gated by RUN_INTEGRATION_TESTS=1, real API calls
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from futuresearch.api_utils import create_client
from futuresearch.generated.models.public_task_type import PublicTaskType
from futuresearch.generated.models.task_progress_info import TaskProgressInfo
from futuresearch.generated.models.task_status import TaskStatus
from futuresearch.generated.models.task_status_response import TaskStatusResponse
from futuresearch.generated.types import Response
from mcp.client import Client
from mcp.server.mcpserver.server import lifespan_wrapper
from mcp.types import TextContent

# Import tools module to trigger @mcp.tool() registration on the MCPServer instance
import futuresearch_mcp.tools  # noqa: F401
from futuresearch_mcp import redis_store
from futuresearch_mcp.app import mcp as mcp_app
from futuresearch_mcp.tool_helpers import SessionContext
from futuresearch_mcp.tools import (
    _RESULTS_ANNOTATIONS,
    futuresearch_results_http,
    futuresearch_results_stdio,
)
from tests.conftest import override_settings

# ── Fixtures / helpers ────────────────────────────────────────


@pytest.fixture
def _http_state(fake_redis):
    """Configure settings for HTTP mode and patch Redis.

    Also swaps futuresearch_results from stdio to HTTP variant, matching server.py startup.
    """
    mcp_app._tool_manager.remove_tool("futuresearch_results")
    mcp_app.tool(
        name="futuresearch_results",
        structured_output=False,
        annotations=_RESULTS_ANNOTATIONS,
    )(futuresearch_results_http)

    with (
        override_settings(transport="streamable-http", upload_secret="test-secret"),
        patch.object(redis_store, "get_redis_client", return_value=fake_redis),
    ):
        yield

    # Restore stdio variant
    mcp_app._tool_manager.remove_tool("futuresearch_results")
    mcp_app.tool(
        name="futuresearch_results",
        structured_output=False,
        annotations=_RESULTS_ANNOTATIONS,
    )(futuresearch_results_stdio)


@asynccontextmanager
async def mcp_client():
    """MCP client connected to the server via in-memory transport.

    Must be used as ``async with mcp_client() as session:`` inside the test
    function (not as a fixture) so the anyio task groups enter and exit in the
    same asyncio task — avoiding cancel-scope conflicts with pytest-asyncio.
    """
    orig_lifespan = mcp_app._lowlevel_server.lifespan

    @asynccontextmanager
    async def _noop_lifespan(_server):
        yield SessionContext(
            client_factory=lambda: MagicMock(token="fake-token"),
            mcp_server_url="http://testserver",
        )

    mcp_app._lowlevel_server.lifespan = lifespan_wrapper(mcp_app, _noop_lifespan)

    try:
        async with Client(mcp_app) as session:
            yield session
    finally:
        mcp_app._lowlevel_server.lifespan = orig_lifespan


def _mock_task(task_id: str | None = None):
    """Create a mock CohortTask returned by SDK async ops."""
    tid = task_id or str(uuid4())
    mock = MagicMock()
    mock.task_id = tid
    return mock


def _mock_session():
    """Create a mock session context manager."""
    session = MagicMock()

    @asynccontextmanager
    async def _fake_create_session(**_kwargs):
        yield session

    return session, _fake_create_session


def _mock_status_response(
    *,
    task_id: str | None = None,
    status: str = "running",
    completed: int = 3,
    total: int = 10,
    failed: int = 0,
    running: int = 2,
) -> Response[TaskStatusResponse]:
    body = TaskStatusResponse(
        task_id=UUID(task_id) if task_id else uuid4(),
        session_id=uuid4(),
        status=TaskStatus(status),
        task_type=PublicTaskType.AGENT,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        progress=TaskProgressInfo(
            pending=total - completed - failed - running,
            running=running,
            completed=completed,
            failed=failed,
            total=total,
        ),
    )
    return Response(status_code=HTTPStatus.OK, content=b"", headers={}, parsed=body)


# ── TestMcpProtocol — always runs (mocked SDK) ───────────────


class TestMcpProtocol:
    """Verify the MCP protocol layer works correctly with mocked SDK calls."""

    @pytest.mark.asyncio
    async def test_list_tools(self, _http_state):
        """list_tools returns all registered tools (including upload_data)."""
        async with mcp_client() as session:
            result = await session.list_tools()
            tool_names = sorted(t.name for t in result.tools)
            expected = sorted(
                [
                    "futuresearch_agent",
                    "futuresearch_balance",
                    "futuresearch_browse_lists",
                    "futuresearch_cancel",
                    "futuresearch_classify",
                    "futuresearch_decision",
                    "futuresearch_dedupe",
                    "futuresearch_forecast",
                    "futuresearch_list_session_tasks",
                    "futuresearch_list_sessions",
                    "futuresearch_merge",
                    "futuresearch_multi_agent",
                    "futuresearch_progress",
                    "futuresearch_rank",
                    "futuresearch_results",
                    "futuresearch_status",
                    "futuresearch_task_cost",
                    "futuresearch_task_data",
                    "futuresearch_task_download",
                    "futuresearch_upload_data",
                    "futuresearch_use_list",
                ]
            )
            assert tool_names == expected

    @pytest.mark.asyncio
    async def test_call_progress_tool(self, _http_state):
        """Check task progress via MCP protocol."""
        task_id = str(uuid4())
        status_resp = _mock_status_response(
            task_id=task_id,
            status="running",
            completed=5,
            total=10,
            running=3,
        )

        async with mcp_client() as session:
            with (
                patch(
                    "futuresearch_mcp.tools._get_client",
                    new_callable=AsyncMock,
                    return_value=MagicMock(token="fake-token"),
                ),
                patch(
                    "futuresearch_mcp.tools.get_task_status_tasks_task_id_status_get.asyncio_detailed",
                    new_callable=AsyncMock,
                    return_value=status_resp,
                ),
                patch("futuresearch_mcp.redis_store.PROGRESS_POLL_DELAY", 0),
            ):
                result = await session.call_tool(
                    "futuresearch_progress",
                    {"params": {"task_id": task_id}},
                )

            assert not result.is_error
            assert isinstance(result.content[-1], TextContent)
            human_text = result.content[-1].text
            assert "5/10" in human_text
            assert "running" in human_text.lower() or "Running" in human_text

    @pytest.mark.asyncio
    async def test_invalid_tool_name(self, _http_state):
        """Calling a non-existent tool returns an error."""
        async with mcp_client() as session:
            result = await session.call_tool("nonexistent_tool", {})
            assert result.is_error

    @pytest.mark.asyncio
    async def test_call_agent_tool(self, _http_state):
        """Submit an agent task via MCP protocol."""
        task_id = str(uuid4())
        mock_task = _mock_task(task_id)
        _, fake_create_session = _mock_session()

        async with mcp_client() as session:
            with (
                patch(
                    "futuresearch_mcp.tools._get_client",
                    new_callable=AsyncMock,
                    return_value=MagicMock(token="fake-token"),
                ),
                patch(
                    "futuresearch_mcp.tools._submit_agent_map",
                    new_callable=AsyncMock,
                    return_value=mock_task,
                ),
                patch(
                    "futuresearch_mcp.tools.create_linked_session",
                    side_effect=fake_create_session,
                ),
            ):
                result = await session.call_tool(
                    "futuresearch_agent",
                    {
                        "params": {
                            "task": "Find the CEO",
                            "data": [{"name": "Anthropic"}],
                        }
                    },
                )

            assert not result.is_error
            assert len(result.content) == 2
            assert isinstance(result.content[0], TextContent)
            widget = json.loads(result.content[0].text)
            assert widget["task_id"] == task_id

    @pytest.mark.asyncio
    async def test_completed_progress_suggests_results(self, _http_state):
        """When progress reports completed, response tells to call futuresearch_results."""
        task_id = str(uuid4())
        status_resp = _mock_status_response(
            task_id=task_id,
            status="completed",
            completed=10,
            total=10,
            failed=0,
            running=0,
        )

        async with mcp_client() as session:
            with (
                patch(
                    "futuresearch_mcp.tools._get_client",
                    new_callable=AsyncMock,
                    return_value=MagicMock(token="fake-token"),
                ),
                patch(
                    "futuresearch_mcp.tools.get_task_status_tasks_task_id_status_get.asyncio_detailed",
                    new_callable=AsyncMock,
                    return_value=status_resp,
                ),
                patch("futuresearch_mcp.redis_store.PROGRESS_POLL_DELAY", 0),
            ):
                result = await session.call_tool(
                    "futuresearch_progress",
                    {"params": {"task_id": task_id}},
                )

            assert not result.is_error
            assert isinstance(result.content[-1], TextContent)
            human_text = result.content[-1].text
            assert "futuresearch_results" in human_text

    @pytest.mark.asyncio
    async def test_call_balance_tool(self, _http_state):
        """Check billing balance via MCP protocol."""
        balance_body = MagicMock()
        balance_body.current_balance_dollars = 42.50
        wrapped = Response(
            status_code=HTTPStatus.OK, content=b"", headers={}, parsed=balance_body
        )

        async with mcp_client() as session:
            with (
                patch(
                    "futuresearch_mcp.tools._get_client",
                    new_callable=AsyncMock,
                    return_value=MagicMock(token="fake-token"),
                ),
                patch(
                    "futuresearch_mcp.tools.get_billing_balance_billing_get.asyncio_detailed",
                    new_callable=AsyncMock,
                    return_value=wrapped,
                ),
            ):
                result = await session.call_tool("futuresearch_balance", {})

            assert not result.is_error
            assert len(result.content) == 1
            assert isinstance(result.content[0], TextContent)
            assert "$42.50" in result.content[0].text

    @pytest.mark.asyncio
    async def test_call_balance_tool_error(self, _http_state):
        """Balance tool returns a friendly error on API failure."""
        async with mcp_client() as session:
            with (
                patch(
                    "futuresearch_mcp.tools._get_client",
                    new_callable=AsyncMock,
                    return_value=MagicMock(token="fake-token"),
                ),
                patch(
                    "futuresearch_mcp.tools.get_billing_balance_billing_get.asyncio_detailed",
                    new_callable=AsyncMock,
                    side_effect=RuntimeError("API down"),
                ),
            ):
                result = await session.call_tool("futuresearch_balance", {})

            assert not result.is_error
            assert len(result.content) == 1
            item = result.content[0]
            assert isinstance(item, TextContent)
            assert "Unexpected error" in item.text


# ── TestMcpE2ERealApi — real API tests ────────────────────────
_skip_unless_integration = pytest.mark.skipif(
    not os.environ.get("RUN_INTEGRATION_TESTS"),
    reason="Set RUN_INTEGRATION_TESTS=1 to run",
)


def _extract_task_id(widget_json: str) -> str:
    data = json.loads(widget_json)
    return data["task_id"]


@_skip_unless_integration
class TestMcpE2ERealApi:
    """Full pipeline through MCP protocol with real FutureSearch API."""

    @pytest.fixture
    def _real_client(self, _http_state):
        """Provide a real FutureSearch SDK client."""
        with create_client() as sdk_client:
            yield sdk_client

    @pytest.mark.asyncio
    async def test_agent_pipeline(self, _real_client, tmp_path):  # noqa: ARG002
        """Submit agent → poll → results via MCP protocol with real API."""
        async with mcp_client() as session:
            with patch(
                "futuresearch_mcp.tools._get_client",
                new_callable=AsyncMock,
                return_value=_real_client,
            ):
                submit_result = await session.call_tool(
                    "futuresearch_agent",
                    {
                        "params": {
                            "task": "Find the company's headquarters city.",
                            "data": [{"name": "Anthropic"}, {"name": "OpenAI"}],
                            "response_schema": {
                                "properties": {
                                    "headquarters": {
                                        "type": "string",
                                        "description": "City where HQ is located",
                                    },
                                },
                                "required": ["headquarters"],
                            },
                        }
                    },
                )

            assert not submit_result.is_error
            assert isinstance(submit_result.content[0], TextContent)
            task_id = _extract_task_id(submit_result.content[0].text)
            print(f"\nSubmitted agent task: {task_id}")

            # Poll until complete
            for _ in range(30):
                with patch(
                    "futuresearch_mcp.tools._get_client",
                    new_callable=AsyncMock,
                    return_value=_real_client,
                ):
                    progress_result = await session.call_tool(
                        "futuresearch_progress",
                        {"params": {"task_id": task_id}},
                    )

                assert not progress_result.is_error
                assert isinstance(progress_result.content[-1], TextContent)
                text = progress_result.content[-1].text
                print(f"  Progress: {text.splitlines()[0]}")

                if "futuresearch_results" in text:
                    break
                if "failed" in text.lower() or "revoked" in text.lower():
                    pytest.fail(f"Task failed: {text}")
            else:
                pytest.fail("Task did not complete within 30 polls")

            # Fetch results
            with (
                patch(
                    "futuresearch_mcp.tools._get_client",
                    new_callable=AsyncMock,
                    return_value=_real_client,
                ),
                patch(
                    "futuresearch_mcp.tools._get_csv_url",
                    return_value="http://test/download",
                ),
                patch(
                    "futuresearch_mcp.tools.redis_store.get_poll_token",
                    new_callable=AsyncMock,
                    return_value="poll-tok",
                ),
            ):
                results = await session.call_tool(
                    "futuresearch_results",
                    {"params": {"task_id": task_id}},
                )

            assert not results.is_error
            assert isinstance(results.content[-1], TextContent)
            print(f"  Results: {results.content[-1].text}")
