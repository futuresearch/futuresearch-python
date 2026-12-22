"""Tests for tool_helpers.py — TaskState, _fetch_task_result, progress_message."""

from __future__ import annotations

import datetime
import time
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from futuresearch.errors import (
    FuturesearchClientError,
    FuturesearchError,
    FuturesearchInsufficientBalanceError,
    FuturesearchServerError,
)
from futuresearch.generated.models.public_task_type import PublicTaskType
from futuresearch.generated.models.task_progress_info import TaskProgressInfo
from futuresearch.generated.models.task_status import TaskStatus
from futuresearch.generated.types import UNSET, Unset

from futuresearch_mcp import redis_store
from futuresearch_mcp.engine_client import _stored_account_id
from futuresearch_mcp.request_context import request_context
from futuresearch_mcp.tool_helpers import (
    TaskState,
    _format_summary_lines,
    _get_client,
    _record_task_ownership,
    _store_task_credential,
    format_sdk_error,
)
from tests.conftest import make_test_context, override_settings


def _make_status_response(
    *,
    status: TaskStatus = TaskStatus.COMPLETED,
    task_type: PublicTaskType = PublicTaskType.AGENT,
    artifact_id: Unset | UUID | None = UNSET,
    session_id: UUID | None = None,
    error: str | Unset | None = UNSET,
    progress: TaskProgressInfo | None = None,
    created_at: datetime.datetime | None = None,
    updated_at: datetime.datetime | None = None,
    additional_properties: dict | None = None,
):
    """Build a mock TaskStatusResponse."""
    resp = MagicMock()
    resp.status = status
    resp.task_type = task_type
    resp.artifact_id = artifact_id
    resp.session_id = session_id
    resp.error = error
    resp.created_at = created_at
    resp.updated_at = updated_at
    resp.additional_properties = additional_properties or {}

    if progress is None:
        p = MagicMock()
        p.completed = 5
        p.failed = 0
        p.running = 0
        p.total = 5
        resp.progress = p
    else:
        resp.progress = progress

    return resp


class TestFormatSdkError:
    def test_doing_is_interpolated_into_prefix(self):
        exc = FuturesearchClientError("Bad request", status_code=400)
        text = format_sdk_error(exc, doing="polling task abc-123")
        assert text.startswith("Error while polling task abc-123: ")

    def test_message_appears_in_output(self):
        exc = FuturesearchClientError("Bad request", status_code=400)
        text = format_sdk_error(exc, doing="x")
        assert "Bad request" in text

    def test_client_error_says_fix_the_request(self):
        exc = FuturesearchClientError("Bad request", status_code=400)
        text = format_sdk_error(exc, doing="x")
        assert "Fix the request" in text

    def test_server_error_says_retry_may_help(self):
        exc = FuturesearchServerError("Internal error", status_code=500)
        text = format_sdk_error(exc, doing="x")
        assert "retrying may help" in text

    def test_base_error_has_no_retry_hint(self):
        exc = FuturesearchError("Generic failure")
        text = format_sdk_error(exc, doing="x")
        assert "retry" not in text.lower()

    def test_status_and_error_code_appear_in_parens(self):
        exc = FuturesearchClientError(
            "Bad request", status_code=400, error_code="VALIDATION_ERROR"
        )
        text = format_sdk_error(exc, doing="x")
        assert "(status=400, code=VALIDATION_ERROR)" in text

    def test_status_only(self):
        exc = FuturesearchClientError("Bad request", status_code=400)
        text = format_sdk_error(exc, doing="x")
        assert "(status=400)" in text

    def test_error_code_only(self):
        exc = FuturesearchError("Generic", error_code="WEIRD")
        text = format_sdk_error(exc, doing="x")
        assert "(code=WEIRD)" in text

    def test_no_fields_no_parens(self):
        exc = FuturesearchError("Generic failure")
        text = format_sdk_error(exc, doing="x")
        # Just the message + trailing period — no metadata parens.
        assert text == "Error while x: Generic failure."

    def test_insufficient_balance_includes_dollar_amounts(self):
        exc = FuturesearchInsufficientBalanceError(
            "Balance too low",
            current_balance_dollars=0.50,
            minimum_required_dollars=2.00,
        )
        text = format_sdk_error(exc, doing="submitting agent task")
        assert "$0.50" in text
        assert "$2.00" in text

    def test_insufficient_balance_has_actionable_hint(self):
        exc = FuturesearchInsufficientBalanceError(
            "Balance too low",
            current_balance_dollars=0.50,
            minimum_required_dollars=2.00,
        )
        text = format_sdk_error(exc, doing="x")
        assert "Top up" in text

    def test_insufficient_balance_uses_balance_template_not_default(self):
        """The specific-exception branch wins — no generic client-error boilerplate."""
        exc = FuturesearchInsufficientBalanceError(
            "Balance too low",
            current_balance_dollars=0.50,
            minimum_required_dollars=2.00,
        )
        text = format_sdk_error(exc, doing="x")
        assert "Fix the request" not in text


class TestTaskStateArtifactId:
    def test_artifact_id_from_uuid(self):
        uid = uuid4()
        resp = _make_status_response(artifact_id=uid)
        ts = TaskState(resp)
        assert ts.artifact_id == str(uid)

    def test_artifact_id_unset(self):
        resp = _make_status_response(artifact_id=UNSET)
        ts = TaskState(resp)
        assert ts.artifact_id == ""

    def test_artifact_id_none(self):
        resp = _make_status_response(artifact_id=None)
        ts = TaskState(resp)
        assert ts.artifact_id == ""


class TestProgressMessageArtifactId:
    def test_completed_message_includes_artifact_id(self):
        uid = uuid4()
        resp = _make_status_response(
            status=TaskStatus.COMPLETED,
            artifact_id=uid,
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-123")
        assert f"Output artifact_id: {uid}" in msg

    def test_completed_message_omits_artifact_id_when_absent(self):
        resp = _make_status_response(
            status=TaskStatus.COMPLETED,
            artifact_id=UNSET,
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-123")
        assert "Output artifact_id" not in msg

    def test_completed_http_mode_includes_artifact_id(self):
        uid = uuid4()
        resp = _make_status_response(
            status=TaskStatus.COMPLETED,
            artifact_id=uid,
        )
        ts = TaskState(resp)
        with override_settings(transport="streamable-http"):
            msg = ts.progress_message("task-456")
        assert f"Output artifact_id: {uid}" in msg
        assert "futuresearch_results" in msg

    def test_running_message_does_not_include_artifact_id(self):
        uid = uuid4()
        resp = _make_status_response(
            status=TaskStatus.RUNNING,
            artifact_id=uid,
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-789")
        assert "Output artifact_id" not in msg

    def test_failed_message_does_not_include_artifact_id(self):
        resp = _make_status_response(
            status=TaskStatus.FAILED,
            error="Something went wrong",
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-err")
        assert "Output artifact_id" not in msg


class TestTerminalWithoutAnError:
    def _state(self, status, completed):
        p = MagicMock()
        p.completed = completed
        p.failed = 10 - completed
        p.running = 0
        p.total = 10
        return TaskState(_make_status_response(status=status, error=None, progress=p))

    def test_revoked_names_the_status_and_the_counts(self):
        msg = self._state(TaskStatus.REVOKED, 6).progress_message("task-rv")

        assert "revoked" in msg
        assert "6/10 rows completed successfully" in msg

    def test_revoked_points_at_the_rows_that_survived(self):
        with override_settings(transport="streamable-http"):
            msg = self._state(TaskStatus.REVOKED, 6).progress_message("task-rv")

        assert "futuresearch_results(task_id='task-rv'" in msg

    def test_nothing_completed_says_so_without_inventing_an_error(self):
        msg = self._state(TaskStatus.FAILED, 0).progress_message("task-none")

        assert "No rows completed successfully" in msg
        assert "Report the error" not in msg

    def test_does_not_claim_an_error_it_was_not_given(self):
        msg = self._state(TaskStatus.REVOKED, 6).progress_message("task-rv")

        assert "None" not in msg


class TestFormatSummaryLines:
    def test_deduplicates_identical_summaries(self):
        summaries = [
            {"summary": "Synthesizing data", "row_index": 17},
            {"summary": "Synthesizing data", "row_index": 29},
        ]
        result = _format_summary_lines(summaries)
        assert result.count("Synthesizing data") == 1
        assert "[Rows 17, 29]" in result

    def test_singular_row_label(self):
        summaries = [{"summary": "Processing", "row_index": 5}]
        result = _format_summary_lines(summaries)
        assert "[Row 5]" in result
        assert "[Rows" not in result

    def test_preserves_order(self):
        summaries = [
            {"summary": "First task", "row_index": 1},
            {"summary": "Second task", "row_index": 2},
        ]
        result = _format_summary_lines(summaries)
        assert result.index("First task") < result.index("Second task")

    def test_empty_list(self):
        assert _format_summary_lines([]) == ""

    def test_no_row_index(self):
        summaries = [{"summary": "No index here"}]
        result = _format_summary_lines(summaries)
        assert "No index here" in result
        assert "[Row" not in result

    def test_mixed_with_and_without_row_index(self):
        summaries = [
            {"summary": "Has index", "row_index": 3},
            {"summary": "No index"},
        ]
        result = _format_summary_lines(summaries)
        assert "[Row 3] Has index" in result
        assert "No index" in result


class TestTaskStateActiveWorkers:
    def test_active_workers_from_additional_properties(self):
        resp = _make_status_response(
            additional_properties={"active_workers": 7, "user_active_workers": 12},
        )
        ts = TaskState(resp)
        assert ts.active_workers == 7
        assert ts.user_active_workers == 12

    def test_active_workers_none_when_absent(self):
        resp = _make_status_response(additional_properties={})
        ts = TaskState(resp)
        assert ts.active_workers is None
        assert ts.user_active_workers is None

    def test_pool_size_still_works(self):
        resp = _make_status_response(
            additional_properties={"pool_size": 30, "active_workers": 5},
        )
        ts = TaskState(resp)
        assert ts.pool_size == 30
        assert ts.active_workers == 5


class TestRevisingStage:
    def test_running_message_warns_that_values_may_change(self):
        resp = _make_status_response(status=TaskStatus.RUNNING)
        resp.stage = "revising"
        ts = TaskState(resp)
        assert ts.is_revising
        assert "Do not report any forecast values" in ts.progress_message("task-r")

    def test_stage_read_from_sdk_without_the_field(self):
        resp = _make_status_response(
            status=TaskStatus.RUNNING, additional_properties={"stage": "revising"}
        )
        assert TaskState(resp).is_revising

    def test_ordinary_running_message_has_no_warning(self):
        ts = TaskState(_make_status_response(status=TaskStatus.RUNNING))
        assert not ts.is_revising
        assert "may still change" not in ts.progress_message("task-n")

    def test_finished_task_is_not_revising(self):
        resp = _make_status_response(status=TaskStatus.COMPLETED)
        resp.stage = "revising"
        assert not TaskState(resp).is_revising


class TestProgressMessageActiveWorkers:
    def test_running_message_includes_active_workers(self):
        p = MagicMock()
        p.completed = 10
        p.failed = 1
        p.running = 5
        p.total = 50
        resp = _make_status_response(
            status=TaskStatus.RUNNING,
            progress=p,
            created_at=datetime.datetime.now(datetime.UTC),
            additional_properties={
                "pool_size": 30,
                "active_workers": 8,
                "user_active_workers": 15,
            },
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-aw")
        assert "active_workers 8" in msg
        assert "user_active_workers 15" in msg
        assert "pool_size 30" in msg

    def test_running_message_omits_active_workers_when_absent(self):
        p = MagicMock()
        p.completed = 10
        p.failed = 0
        p.running = 5
        p.total = 50
        resp = _make_status_response(
            status=TaskStatus.RUNNING,
            progress=p,
            created_at=datetime.datetime.now(datetime.UTC),
            additional_properties={"pool_size": 30},
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-no-aw")
        assert "active_workers" not in msg
        assert "user_active_workers" not in msg
        assert "pool_size 30" in msg


class TestErrorTerminalMessage:
    """Tests for _error_terminal_message — partial vs total failure messaging."""

    def test_partial_failure_stdio_mode(self):
        """Partial failure in stdio mode directs to futuresearch_results with output_path."""
        p = MagicMock()
        p.completed = 7
        p.failed = 3
        p.running = 0
        p.total = 10
        resp = _make_status_response(
            status=TaskStatus.FAILED,
            error="3/10 rows failed",
            progress=p,
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-pf")
        assert "Task failed: 3/10 rows failed" in msg
        assert "7/10 rows completed successfully" in msg
        assert "futuresearch_results" in msg
        assert "output_path=" in msg
        assert "_status='failed'" in msg

    def test_partial_failure_http_mode(self):
        """Partial failure in HTTP mode directs to futuresearch_results with page_size."""
        p = MagicMock()
        p.completed = 7
        p.failed = 3
        p.running = 0
        p.total = 10
        resp = _make_status_response(
            status=TaskStatus.FAILED,
            error="3/10 rows failed",
            progress=p,
        )
        ts = TaskState(resp)
        with override_settings(transport="streamable-http"):
            msg = ts.progress_message("task-pf-http")
        assert "7/10 rows completed successfully" in msg
        assert "page_size=" in msg
        assert "futuresearch_results" in msg

    def test_total_failure_no_completed_rows(self):
        """Total failure (0 completed) shows 'no rows completed' message."""
        p = MagicMock()
        p.completed = 0
        p.failed = 10
        p.running = 0
        p.total = 10
        resp = _make_status_response(
            status=TaskStatus.FAILED,
            error="10/10 rows failed",
            progress=p,
        )
        ts = TaskState(resp)
        msg = ts.progress_message("task-tf")
        assert "No rows completed successfully" in msg
        assert "futuresearch_results" not in msg


# ── Account resolution / precedence tests ─────────────────────────────


def _client_mock():
    client = MagicMock()
    client.with_headers = MagicMock(return_value=client)
    return client


class TestAccountHeaderPrecedence:
    @pytest.mark.asyncio
    async def test_inbound_header_wins_over_stored_selection(self):
        """An explicit x-cohort-account-id header is never overridden."""
        client = _client_mock()
        ctx = make_test_context(client)
        ctx.session.client_params = None
        with (
            request_context(
                user_agent="", conversation_id="", cohort_account_id="header-acct"
            ),
            patch(
                "futuresearch_mcp.engine_client._stored_account_id",
                new_callable=AsyncMock,
                return_value="stored-acct",
            ),
        ):
            await _get_client(ctx)

        headers = client.with_headers.call_args[0][0]
        assert headers["x-cohort-account-id"] == "header-acct"

    @pytest.mark.asyncio
    async def test_stored_selection_used_when_no_header(self):
        client = _client_mock()
        ctx = make_test_context(client)
        ctx.session.client_params = None
        with (
            request_context(user_agent="", conversation_id="", cohort_account_id=""),
            patch(
                "futuresearch_mcp.engine_client._stored_account_id",
                new_callable=AsyncMock,
                return_value="stored-acct",
            ),
        ):
            await _get_client(ctx)

        headers = client.with_headers.call_args[0][0]
        assert headers["x-cohort-account-id"] == "stored-acct"


class TestStoreTaskCredential:
    """A task must not be pinned to a credential that expires before it does."""

    @pytest.mark.asyncio
    async def test_api_key_stored_verbatim(self, fake_redis):
        """API keys don't expire, so there is nothing to keep live."""
        with patch.object(redis_store, "get_redis_client", return_value=fake_redis):
            await _store_task_credential("task-k", "sk-cho-abc123")

            assert await redis_store.get_task_token("task-k") == "sk-cho-abc123"
            assert await redis_store.get_task_owner("task-k") is None

    @pytest.mark.asyncio
    async def test_jwt_stored_as_owner_reference(self, fake_redis):
        access_token = MagicMock()
        access_token.client_id = "user-7"
        access_token.expires_at = int(time.time()) + 3600

        with (
            patch.object(redis_store, "get_redis_client", return_value=fake_redis),
            patch(
                "futuresearch_mcp.tool_helpers.get_access_token",
                return_value=access_token,
            ),
        ):
            await _store_task_credential("task-j", "the-jwt")

            assert await redis_store.get_task_owner("task-j") == "user-7"
            assert await redis_store.get_user_token("user-7") == "the-jwt"
            # The JWT itself is never frozen against the task.
            assert await redis_store.get_task_token("task-j") is None
            assert await redis_store.get_task_credential("task-j") == "the-jwt"


class TestRecordTaskOwnership:
    @pytest.mark.asyncio
    async def test_records_the_submitting_account(self, fake_redis):
        """The selected account is persisted, not just applied to the submission."""
        with (
            patch.object(redis_store, "get_redis_client", return_value=fake_redis),
            request_context(
                user_agent="", conversation_id="", cohort_account_id="team-acct"
            ),
        ):
            await _record_task_ownership("task-t", "sk-cho-abc123")

            assert await redis_store.get_task_account("task-t") == "team-acct"


class TestResolveStoredAccountId:
    @pytest.mark.asyncio
    async def test_stdio_mode_returns_empty(self):
        # Default test transport is stdio — no stored selection concept.
        assert await _stored_account_id() == ""

    @pytest.mark.asyncio
    async def test_http_mode_reads_redis(self):
        access_token = MagicMock()
        access_token.token = "tok"
        with (
            override_settings(transport="streamable-http"),
            patch(
                "futuresearch_mcp.engine_client.get_access_token",
                return_value=access_token,
            ),
            patch(
                "futuresearch_mcp.engine_client.redis_store.get_account_selection",
                new_callable=AsyncMock,
                return_value="acct-9",
            ),
        ):
            assert await _stored_account_id() == "acct-9"

    @pytest.mark.asyncio
    async def test_http_mode_unauthenticated_returns_empty(self):
        with (
            override_settings(transport="streamable-http"),
            patch(
                "futuresearch_mcp.engine_client.get_access_token",
                return_value=None,
            ),
        ):
            assert await _stored_account_id() == ""
