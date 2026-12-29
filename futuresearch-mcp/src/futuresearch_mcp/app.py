"""MCPServer application instance, lifespans, and resource handlers."""

import logging
from contextlib import asynccontextmanager
from importlib.metadata import version

from futuresearch.api_utils import create_client as _create_sdk_client
from futuresearch.generated.api.billing.get_billing_balance_billing_get import (
    asyncio as get_billing,
)
from futuresearch.generated.client import AuthenticatedClient
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import MCPServer

from futuresearch_mcp.config import settings
from futuresearch_mcp.engine_client import build_engine_client
from futuresearch_mcp.redis_store import get_redis_client
from futuresearch_mcp.request_context import get_cohort_account_id
from futuresearch_mcp.tool_helpers import SessionContext


@asynccontextmanager
async def stdio_lifespan(_server: MCPServer):
    """Initialize singleton client and validate credentials on startup (stdio mode)."""
    try:
        with _create_sdk_client() as client:
            response = await get_billing(client=client)
            if response is None:
                raise RuntimeError("Failed to authenticate with futuresearch API")
            yield SessionContext(client_factory=lambda: client)
    except Exception as e:
        logging.getLogger(__name__).error("futuresearch-mcp startup failed: %r", e)
        raise


@asynccontextmanager
async def http_lifespan(_server: MCPServer):
    """HTTP mode lifespan — verify Redis on startup.

    NOTE: This runs once, when the server starts, and its context is shared by
    every request. Nothing per-request belongs in it: the client factory reads
    the caller's token at call time.
    """
    redis_client = get_redis_client()
    await redis_client.ping()  # pyright: ignore[reportGeneralTypeIssues]

    def _http_client_factory() -> AuthenticatedClient:
        access_token = get_access_token()
        if access_token is None:
            raise RuntimeError("Not authenticated")
        # Reading the login-time selection needs an await, which a factory
        # cannot do, so only the inbound header is available here.
        return build_engine_client(
            token=access_token.token, account_id=get_cohort_account_id()
        )

    yield SessionContext(
        client_factory=_http_client_factory,
        mcp_server_url=settings.mcp_sandbox_url or settings.mcp_server_url,
    )


@asynccontextmanager
async def no_auth_http_lifespan(_server: MCPServer):
    """HTTP no-auth mode: singleton client from API key, verify Redis."""
    redis_client = get_redis_client()
    await redis_client.ping()  # pyright: ignore[reportGeneralTypeIssues]

    with _create_sdk_client() as client:
        response = await get_billing(client=client)
        if response is None:
            raise RuntimeError("Failed to authenticate with futuresearch API")
        yield SessionContext(
            client_factory=lambda: client,
            mcp_server_url=settings.mcp_sandbox_url or settings.mcp_server_url,
        )


_INSTRUCTIONS_COMMON = f"""\
You are connected to the FutureSearch MCP server. FutureSearch is an AI forecasting \
service: it turns questions about the future into probabilities, dates, and numeric \
estimates, validated against a public track record on real markets and Metaculus \
tournaments. The server also provides web research agents and dataset tools, \
typically used to build the inputs to a forecasting run.

## Getting data

Most operations need an input dataset. If the user provides a CSV, start from that. \
Otherwise, help them find one:

1. **Built-in lists** — check `futuresearch_browse_lists` first (fast and free). \
Call with no filters to see all available lists. Many analyses start from one of these.
2. **URLs** — upload from a URL or Google Sheet via `futuresearch_upload_data`.
3. **From memory** — if you know a good starting list, generate it as inline `data`.
4. **multi_agent** — dispatch parallel research agents (by `effort_level`) on \
different angles, then synthesize. Slow (3-5 min) so prefer the options above. \
**To generate a list from nothing, pass `data=[]` (empty list), set `return_table=True`, \
and provide a `response_schema` defining the fields per item.** Without these, results \
come back as a single text string. For one-shot enrichment of existing rows, use \
`futuresearch_agent` (one agent per row).

## Choosing the right operation

1. **Forecast**: questions about the future. Best prediction accuracy.
2. **Decision**: what would follow from a choice, the user's or anyone else's \
(a company, a regulator, a government): the outcome is forecast under each option. \
Use it whenever someone is weighing a choice, even if what they typed is a question \
about the world, or whenever the "if" is something someone chooses. Put what the \
forecaster cannot look up about the decider in context.
3. **Agent**: open-ended web research when Forecast and Decision don't fit. \
Pass `response_schema` for multi-field output (see below). Don't add \
reasoning/justification fields. Users can inspect the research behind each row.
4. **Deprecated**: Classify, Rank, Dedupe and Merge still work but will be removed. \
For a label or a score per row use futuresearch_agent with a response_schema.

## Specifying the response schema (Agent, Multi-Agent, Rank)

Agent, Multi-Agent, and Rank accept a `response_schema` parameter. If omitted, results \
default to a single `{{"answer": string}}` field. Pass it whenever you need typed or \
multi-field output. The schema is a JSON Schema object:

```json
{{"type": "object", "properties": {{"avg_temp_celsius": {{"type": "number", "description": "Average annual temperature in Celsius"}}, "data_source": {{"type": "string", "description": "Source of the data"}}}}, "required": ["avg_temp_celsius", "data_source"]}}
```

- Use descriptive field names with units (e.g. `population_millions`, `revenue_usd`)
- Mark fields as `required` unless the data may legitimately be unavailable for some rows
- Do NOT describe the desired output columns only in the `task` prompt — the schema \
is what controls the output structure

## Workflow
1. **Ingest data** — pass `data` (inline list of dicts) or an `artifact_id` \
(from `futuresearch_upload_data` or `futuresearch_request_upload_url`) to any processing tool.
2. **Submit** — call a processing tool (futuresearch_agent, futuresearch_classify, \
futuresearch_rank, futuresearch_dedupe, futuresearch_merge, futuresearch_forecast, \
futuresearch_decision). It returns a task_id immediately.
3. **Poll** — follow the instruction in the submission response. It will tell you \
exactly which tool to call next (`futuresearch_status` or `futuresearch_progress`). \
Do NOT override that instruction — use the tool it specifies.
4. **Results** — follow the instruction from the polling tool. If it says results \
are in the widget, do NOT call futuresearch_results. Otherwise, call \
`futuresearch_results(task_id)` to retrieve the output.

## Session and artifact reuse

Every operation creates a session. After your first operation or upload, **always pass \
the returned `session_id`** to subsequent operations to keep tasks grouped. You may \
pass `session_id` together with `session_name` — the session is resumed and renamed \
to the given name. When an operation completes, its `artifact_id` can be passed \
directly to the next operation instead of re-uploading data.

## Key rules
- Be concise. Keep summaries to 1-2 sentences. Do not output markdown tables, \
bullet lists of data rows, JSON, or CSV in chat — the user can see results \
directly. Only render a table if the user explicitly asks for one.
- Never guess or fabricate results — always wait for the task to complete.
- For small datasets (<= {settings.auto_page_size_threshold} rows), prefer passing `data` directly.
- For larger datasets, use `futuresearch_upload_data` to get an artifact_id first.
- After presenting results, mention that the output can be used as input to another \
operation (e.g. classify then rank, upload then forecast).
"""

_INSTRUCTIONS_STDIO = (
    _INSTRUCTIONS_COMMON
    + """\
## Data ingestion (local mode)
- `futuresearch_upload_data(source="/path/to/file.csv")` — upload a local CSV file.
- `futuresearch_upload_data(source="https://...")` — upload from a URL (Google Sheets supported).
- Or pass `data=[{"col": "val"}, ...]` directly to any processing tool.

## Results
- `futuresearch_results(task_id, output_path="/path/to/output.csv")` saves results as CSV.
"""
)


def _build_instructions_http() -> str:
    threshold = settings.auto_page_size_threshold
    return (
        _INSTRUCTIONS_COMMON
        + f"""\
## Data ingestion (remote mode)
- `futuresearch_upload_data(source="https://...")` — upload from a URL (Google Sheets supported).
- For local/sandbox files, use `futuresearch_request_upload_url(filename="data.csv")`, \
then execute the returned curl command, then use the artifact_id from the response.
- Or pass `data=[{{"col": "val"}}, ...]` directly to any processing tool.
- Do NOT pass local file paths to `futuresearch_upload_data` — it will fail in remote mode.

## Results
- Follow the instruction from the polling tool. If it says results are in the widget, \
do NOT call futuresearch_results — the widget handles display automatically.
- Otherwise, call `futuresearch_results(task_id, page_size=N)` when the task completes. \
For small tasks ({threshold} or fewer rows), set page_size to the total. \
For larger tasks, set page_size to {threshold} to load the first batch.
- The user always has access to all rows via the table view and download link.
- After reviewing the loaded results, ask the user what they'd like to do next. \
Remind them that this output can be used as input to another operation (e.g. further enrichment, filtering, ranking).
- Use offset to paginate through larger datasets if the user wants to see more.
"""
    )


def get_instructions(is_http: bool) -> str:
    """Return server instructions appropriate for the transport mode."""
    return _build_instructions_http() if is_http else _INSTRUCTIONS_STDIO


mcp = MCPServer(
    "futuresearch_mcp",
    version=version("futuresearch-mcp"),
    instructions=_INSTRUCTIONS_STDIO,
    lifespan=stdio_lifespan,
)
