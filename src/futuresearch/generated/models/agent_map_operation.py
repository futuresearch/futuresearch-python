from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.agent_map_operation_budget_awareness_type_0 import AgentMapOperationBudgetAwarenessType0
from ..models.agent_map_operation_prompt_style_type_0 import AgentMapOperationPromptStyleType0
from ..models.agent_map_operation_tool_description_style_type_0 import AgentMapOperationToolDescriptionStyleType0
from ..models.llm_enum_public import LLMEnumPublic
from ..models.public_effort_level import PublicEffortLevel
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.agent_map_operation_input_type_1_item import AgentMapOperationInputType1Item
    from ..models.agent_map_operation_input_type_2 import AgentMapOperationInputType2
    from ..models.agent_map_operation_response_schema_type_0 import AgentMapOperationResponseSchemaType0
    from ..models.claude_agent_harness import ClaudeAgentHarness
    from ..models.llm_page_reader import LlmPageReader
    from ..models.mcp_server_spec import McpServerSpec
    from ..models.open_ai_agent_harness import OpenAiAgentHarness
    from ..models.paginated_page_reader import PaginatedPageReader


T = TypeVar("T", bound="AgentMapOperation")


@_attrs_define
class AgentMapOperation:
    """
    Attributes:
        input_ (AgentMapOperationInputType2 | list[AgentMapOperationInputType1Item] | UUID): The input data as a) the ID
            of an existing artifact, b) a single record in the form of a JSON object, or c) a table of records in the form
            of a list of JSON objects
        task (str): Instructions for the AI agent to execute per row
        session_id (None | Unset | UUID): Session ID. If not provided, a new session is auto-created for this task.
        webhook_url (None | str | Unset): Not supported: task webhooks are disabled and any value is rejected. Poll GET
            /tasks/{task_id}/status instead.
        response_schema (AgentMapOperationResponseSchemaType0 | None | Unset): JSON Schema for the response format. If
            not provided, use default answer schema.
        llm (LLMEnumPublic | None | Unset): LLM to use for each agent. Required when effort_level is not set.
        effort_level (None | PublicEffortLevel | Unset): Effort level preset: low (quick), medium (balanced), high
            (thorough). Mutually exclusive with llm/iteration_budget/include_reasoning - use either a preset or custom
            params, not both. If not specified, you must provide all individual parameters (llm, iteration_budget,
            include_reasoning).
        join_with_input (bool | Unset): If True, merge agent output with input row. If False, output only agent results.
            Default: True.
        iteration_budget (int | None | Unset): Number of agent iterations per row (0-100). Required when effort_level is
            not set.
        include_reasoning (bool | None | Unset): Include reasoning notes in the response. Required when effort_level is
            not set.
        include_research (bool | None | Unset): Deprecated: use include_reasoning instead. Include research notes in the
            response. Required when effort_level is not set.
        enforce_row_independence (bool | Unset): If True, each agent runs completely independently without being
            affected by other agents. Disables adaptive budget adjustment and straggler management, ensuring agents are not
            hurried or given iteration limits based on other agents' progress. Use this when consistent per-row behavior is
            more important than overall throughput. Default: False.
        document_query_llm (LLMEnumPublic | None | Unset): LLM to use for the document query tool (QDLLM) that reads and
            extracts information from web pages. If not provided, defaults to the system default.
        return_list (bool | Unset): If True, treat each row's agent output as a list of records and emit one output row
            per item (with an `_expand_index` column). The `response_schema` should describe a single item; the worker wraps
            it in a list automatically. Do not pre-wrap your schema. Default: False.
        extra_notification_text (None | str | Unset): Optional text appended to every inter-iteration notification the
            agent receives. Useful for nudging behavior across all steps (e.g. a premortem reminder) without changing the
            task prompt.
        budget_awareness (AgentMapOperationBudgetAwarenessType0 | None | Unset): How the per-turn status line frames the
            agent budget: 'iterations' (default) is the iteration counter; 'context' replaces it with live context-window
            usage so the agent can pace itself and report before the window runs out. In context mode iteration_budget is
            ignored (pass any valid value): the context give-up is the budget.
        hard_iteration_cap (int | None | Unset): Context budgeting only: end the run after this many iterations through
            the same give-up turn as context exhaustion, so the row still gets an answer. Silent: nothing the agent sees
            mentions it. Requires budget_awareness='context'; default off.
        parallel_tool_calls (bool | None | Unset): When False, each agent turn makes exactly one tool call (sequential
            research). Default keeps parallel tool calls on.
        prompt_style (AgentMapOperationPromptStyleType0 | None | Unset): 'minimal' strips the agent's system prompt and
            loop scaffold to the bare protocol (no behavioral coaching). Retro tasks keep the one-line date block so the
            agent takes the anchor date as today; live tasks get no date line. 'bare' goes further: the task text is sent
            verbatim (no wrapper), the REPORT_RESULT contract is stated once, the per-turn reminder is dropped, and inline
            citations are forced off.
        extra_task_text (None | str | Unset): Optional text appended once to the end of the agent's task message (e.g.
            an encouragement to plan up front and research thoroughly).
        tool_description_style (AgentMapOperationToolDescriptionStyleType0 | None | Unset): 'brief' sends each tool's
            plain description instead of the long-form usage guidance.
        agent_harness (ClaudeAgentHarness | None | OpenAiAgentHarness | Unset): Run each row through a self-driving
            agent SDK (Claude Agent SDK or OpenAI Agents SDK) instead of the native ReAct loop. Mutually exclusive with
            effort_level/llm/iteration_budget/extra_notification_text and with return_list. Internal accounts only.
        page_reader (LlmPageReader | None | PaginatedPageReader | Unset): How the agent reads web pages: {"type": "llm",
            "model": ...} (a reader LLM answers the agent's query about the page; the default) or {"type": "paginated",
            "page_size_chars": 50000} (the agent reads the page text itself, one page at a time). An llm page_reader cannot
            be combined with document_query_llm (give the reader model once, as page_reader.model); a paginated one can, in
            which case document_query_llm is only the checklist-extraction model. Internal accounts only.
        mcp_servers (list[McpServerSpec] | None | Unset): MCP servers whose tools each agent gets, next to web search,
            the page reader and REPORT_RESULT. Listed once when the task starts. Internal accounts only, and only hosts on
            the engine's allow-list.
        system_message (None | str | Unset): The agents' system message, verbatim, instead of ours. Pair with
            prompt_style='bare' to also send the task verbatim. Internal accounts only.
        date_context (bool | None | Unset): False drops the system line giving today's date, for a task that sets its
            own (e.g. a persona's 'Today is 2001-04-20'), which that line would contradict. Default: the line is sent. Under
            retro date cutoffs the line carries the retro date, so with a caller system_message turning it off leaves the
            date entirely to that message.
        builtin_tools (bool | None | Unset): False gives each agent no web search or page reader: only the tools of its
            mcp_servers, and REPORT_RESULT. For a task with its own environment (a mailbox, a codebase) that the open web
            would change, or a single structured call with no tools at all. Default: they are included.
    """

    input_: AgentMapOperationInputType2 | list[AgentMapOperationInputType1Item] | UUID
    task: str
    session_id: None | Unset | UUID = UNSET
    webhook_url: None | str | Unset = UNSET
    response_schema: AgentMapOperationResponseSchemaType0 | None | Unset = UNSET
    llm: LLMEnumPublic | None | Unset = UNSET
    effort_level: None | PublicEffortLevel | Unset = UNSET
    join_with_input: bool | Unset = True
    iteration_budget: int | None | Unset = UNSET
    include_reasoning: bool | None | Unset = UNSET
    include_research: bool | None | Unset = UNSET
    enforce_row_independence: bool | Unset = False
    document_query_llm: LLMEnumPublic | None | Unset = UNSET
    return_list: bool | Unset = False
    extra_notification_text: None | str | Unset = UNSET
    budget_awareness: AgentMapOperationBudgetAwarenessType0 | None | Unset = UNSET
    hard_iteration_cap: int | None | Unset = UNSET
    parallel_tool_calls: bool | None | Unset = UNSET
    prompt_style: AgentMapOperationPromptStyleType0 | None | Unset = UNSET
    extra_task_text: None | str | Unset = UNSET
    tool_description_style: AgentMapOperationToolDescriptionStyleType0 | None | Unset = UNSET
    agent_harness: ClaudeAgentHarness | None | OpenAiAgentHarness | Unset = UNSET
    page_reader: LlmPageReader | None | PaginatedPageReader | Unset = UNSET
    mcp_servers: list[McpServerSpec] | None | Unset = UNSET
    system_message: None | str | Unset = UNSET
    date_context: bool | None | Unset = UNSET
    builtin_tools: bool | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.agent_map_operation_response_schema_type_0 import AgentMapOperationResponseSchemaType0
        from ..models.claude_agent_harness import ClaudeAgentHarness
        from ..models.llm_page_reader import LlmPageReader
        from ..models.open_ai_agent_harness import OpenAiAgentHarness
        from ..models.paginated_page_reader import PaginatedPageReader

        input_: dict[str, Any] | list[dict[str, Any]] | str
        if isinstance(self.input_, UUID):
            input_ = str(self.input_)
        elif isinstance(self.input_, list):
            input_ = []
            for input_type_1_item_data in self.input_:
                input_type_1_item = input_type_1_item_data.to_dict()
                input_.append(input_type_1_item)

        else:
            input_ = self.input_.to_dict()

        task = self.task

        session_id: None | str | Unset
        if isinstance(self.session_id, Unset):
            session_id = UNSET
        elif isinstance(self.session_id, UUID):
            session_id = str(self.session_id)
        else:
            session_id = self.session_id

        webhook_url: None | str | Unset
        if isinstance(self.webhook_url, Unset):
            webhook_url = UNSET
        else:
            webhook_url = self.webhook_url

        response_schema: dict[str, Any] | None | Unset
        if isinstance(self.response_schema, Unset):
            response_schema = UNSET
        elif isinstance(self.response_schema, AgentMapOperationResponseSchemaType0):
            response_schema = self.response_schema.to_dict()
        else:
            response_schema = self.response_schema

        llm: None | str | Unset
        if isinstance(self.llm, Unset):
            llm = UNSET
        elif isinstance(self.llm, LLMEnumPublic):
            llm = self.llm.value
        else:
            llm = self.llm

        effort_level: None | str | Unset
        if isinstance(self.effort_level, Unset):
            effort_level = UNSET
        elif isinstance(self.effort_level, PublicEffortLevel):
            effort_level = self.effort_level.value
        else:
            effort_level = self.effort_level

        join_with_input = self.join_with_input

        iteration_budget: int | None | Unset
        if isinstance(self.iteration_budget, Unset):
            iteration_budget = UNSET
        else:
            iteration_budget = self.iteration_budget

        include_reasoning: bool | None | Unset
        if isinstance(self.include_reasoning, Unset):
            include_reasoning = UNSET
        else:
            include_reasoning = self.include_reasoning

        include_research: bool | None | Unset
        if isinstance(self.include_research, Unset):
            include_research = UNSET
        else:
            include_research = self.include_research

        enforce_row_independence = self.enforce_row_independence

        document_query_llm: None | str | Unset
        if isinstance(self.document_query_llm, Unset):
            document_query_llm = UNSET
        elif isinstance(self.document_query_llm, LLMEnumPublic):
            document_query_llm = self.document_query_llm.value
        else:
            document_query_llm = self.document_query_llm

        return_list = self.return_list

        extra_notification_text: None | str | Unset
        if isinstance(self.extra_notification_text, Unset):
            extra_notification_text = UNSET
        else:
            extra_notification_text = self.extra_notification_text

        budget_awareness: None | str | Unset
        if isinstance(self.budget_awareness, Unset):
            budget_awareness = UNSET
        elif isinstance(self.budget_awareness, AgentMapOperationBudgetAwarenessType0):
            budget_awareness = self.budget_awareness.value
        else:
            budget_awareness = self.budget_awareness

        hard_iteration_cap: int | None | Unset
        if isinstance(self.hard_iteration_cap, Unset):
            hard_iteration_cap = UNSET
        else:
            hard_iteration_cap = self.hard_iteration_cap

        parallel_tool_calls: bool | None | Unset
        if isinstance(self.parallel_tool_calls, Unset):
            parallel_tool_calls = UNSET
        else:
            parallel_tool_calls = self.parallel_tool_calls

        prompt_style: None | str | Unset
        if isinstance(self.prompt_style, Unset):
            prompt_style = UNSET
        elif isinstance(self.prompt_style, AgentMapOperationPromptStyleType0):
            prompt_style = self.prompt_style.value
        else:
            prompt_style = self.prompt_style

        extra_task_text: None | str | Unset
        if isinstance(self.extra_task_text, Unset):
            extra_task_text = UNSET
        else:
            extra_task_text = self.extra_task_text

        tool_description_style: None | str | Unset
        if isinstance(self.tool_description_style, Unset):
            tool_description_style = UNSET
        elif isinstance(self.tool_description_style, AgentMapOperationToolDescriptionStyleType0):
            tool_description_style = self.tool_description_style.value
        else:
            tool_description_style = self.tool_description_style

        agent_harness: dict[str, Any] | None | Unset
        if isinstance(self.agent_harness, Unset):
            agent_harness = UNSET
        elif isinstance(self.agent_harness, ClaudeAgentHarness):
            agent_harness = self.agent_harness.to_dict()
        elif isinstance(self.agent_harness, OpenAiAgentHarness):
            agent_harness = self.agent_harness.to_dict()
        else:
            agent_harness = self.agent_harness

        page_reader: dict[str, Any] | None | Unset
        if isinstance(self.page_reader, Unset):
            page_reader = UNSET
        elif isinstance(self.page_reader, LlmPageReader):
            page_reader = self.page_reader.to_dict()
        elif isinstance(self.page_reader, PaginatedPageReader):
            page_reader = self.page_reader.to_dict()
        else:
            page_reader = self.page_reader

        mcp_servers: list[dict[str, Any]] | None | Unset
        if isinstance(self.mcp_servers, Unset):
            mcp_servers = UNSET
        elif isinstance(self.mcp_servers, list):
            mcp_servers = []
            for mcp_servers_type_0_item_data in self.mcp_servers:
                mcp_servers_type_0_item = mcp_servers_type_0_item_data.to_dict()
                mcp_servers.append(mcp_servers_type_0_item)

        else:
            mcp_servers = self.mcp_servers

        system_message: None | str | Unset
        if isinstance(self.system_message, Unset):
            system_message = UNSET
        else:
            system_message = self.system_message

        date_context: bool | None | Unset
        if isinstance(self.date_context, Unset):
            date_context = UNSET
        else:
            date_context = self.date_context

        builtin_tools: bool | None | Unset
        if isinstance(self.builtin_tools, Unset):
            builtin_tools = UNSET
        else:
            builtin_tools = self.builtin_tools

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "input": input_,
                "task": task,
            }
        )
        if session_id is not UNSET:
            field_dict["session_id"] = session_id
        if webhook_url is not UNSET:
            field_dict["webhook_url"] = webhook_url
        if response_schema is not UNSET:
            field_dict["response_schema"] = response_schema
        if llm is not UNSET:
            field_dict["llm"] = llm
        if effort_level is not UNSET:
            field_dict["effort_level"] = effort_level
        if join_with_input is not UNSET:
            field_dict["join_with_input"] = join_with_input
        if iteration_budget is not UNSET:
            field_dict["iteration_budget"] = iteration_budget
        if include_reasoning is not UNSET:
            field_dict["include_reasoning"] = include_reasoning
        if include_research is not UNSET:
            field_dict["include_research"] = include_research
        if enforce_row_independence is not UNSET:
            field_dict["enforce_row_independence"] = enforce_row_independence
        if document_query_llm is not UNSET:
            field_dict["document_query_llm"] = document_query_llm
        if return_list is not UNSET:
            field_dict["return_list"] = return_list
        if extra_notification_text is not UNSET:
            field_dict["extra_notification_text"] = extra_notification_text
        if budget_awareness is not UNSET:
            field_dict["budget_awareness"] = budget_awareness
        if hard_iteration_cap is not UNSET:
            field_dict["hard_iteration_cap"] = hard_iteration_cap
        if parallel_tool_calls is not UNSET:
            field_dict["parallel_tool_calls"] = parallel_tool_calls
        if prompt_style is not UNSET:
            field_dict["prompt_style"] = prompt_style
        if extra_task_text is not UNSET:
            field_dict["extra_task_text"] = extra_task_text
        if tool_description_style is not UNSET:
            field_dict["tool_description_style"] = tool_description_style
        if agent_harness is not UNSET:
            field_dict["agent_harness"] = agent_harness
        if page_reader is not UNSET:
            field_dict["page_reader"] = page_reader
        if mcp_servers is not UNSET:
            field_dict["mcp_servers"] = mcp_servers
        if system_message is not UNSET:
            field_dict["system_message"] = system_message
        if date_context is not UNSET:
            field_dict["date_context"] = date_context
        if builtin_tools is not UNSET:
            field_dict["builtin_tools"] = builtin_tools

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.agent_map_operation_input_type_1_item import AgentMapOperationInputType1Item
        from ..models.agent_map_operation_input_type_2 import AgentMapOperationInputType2
        from ..models.agent_map_operation_response_schema_type_0 import AgentMapOperationResponseSchemaType0
        from ..models.claude_agent_harness import ClaudeAgentHarness
        from ..models.llm_page_reader import LlmPageReader
        from ..models.mcp_server_spec import McpServerSpec
        from ..models.open_ai_agent_harness import OpenAiAgentHarness
        from ..models.paginated_page_reader import PaginatedPageReader

        d = dict(src_dict)

        def _parse_input_(data: object) -> AgentMapOperationInputType2 | list[AgentMapOperationInputType1Item] | UUID:
            try:
                if not isinstance(data, str):
                    raise TypeError()
                input_type_0 = UUID(data)

                return input_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            try:
                if not isinstance(data, list):
                    raise TypeError()
                input_type_1 = []
                _input_type_1 = data
                for input_type_1_item_data in _input_type_1:
                    input_type_1_item = AgentMapOperationInputType1Item.from_dict(input_type_1_item_data)

                    input_type_1.append(input_type_1_item)

                return input_type_1
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            if not isinstance(data, dict):
                raise TypeError()
            input_type_2 = AgentMapOperationInputType2.from_dict(data)

            return input_type_2

        input_ = _parse_input_(d.pop("input"))

        task = d.pop("task")

        def _parse_session_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                session_id_type_0 = UUID(data)

                return session_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        session_id = _parse_session_id(d.pop("session_id", UNSET))

        def _parse_webhook_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        webhook_url = _parse_webhook_url(d.pop("webhook_url", UNSET))

        def _parse_response_schema(data: object) -> AgentMapOperationResponseSchemaType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                response_schema_type_0 = AgentMapOperationResponseSchemaType0.from_dict(data)

                return response_schema_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AgentMapOperationResponseSchemaType0 | None | Unset, data)

        response_schema = _parse_response_schema(d.pop("response_schema", UNSET))

        def _parse_llm(data: object) -> LLMEnumPublic | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                llm_type_0 = LLMEnumPublic(data)

                return llm_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LLMEnumPublic | None | Unset, data)

        llm = _parse_llm(d.pop("llm", UNSET))

        def _parse_effort_level(data: object) -> None | PublicEffortLevel | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                effort_level_type_0 = PublicEffortLevel(data)

                return effort_level_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicEffortLevel | Unset, data)

        effort_level = _parse_effort_level(d.pop("effort_level", UNSET))

        join_with_input = d.pop("join_with_input", UNSET)

        def _parse_iteration_budget(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        iteration_budget = _parse_iteration_budget(d.pop("iteration_budget", UNSET))

        def _parse_include_reasoning(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        include_reasoning = _parse_include_reasoning(d.pop("include_reasoning", UNSET))

        def _parse_include_research(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        include_research = _parse_include_research(d.pop("include_research", UNSET))

        enforce_row_independence = d.pop("enforce_row_independence", UNSET)

        def _parse_document_query_llm(data: object) -> LLMEnumPublic | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                document_query_llm_type_0 = LLMEnumPublic(data)

                return document_query_llm_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LLMEnumPublic | None | Unset, data)

        document_query_llm = _parse_document_query_llm(d.pop("document_query_llm", UNSET))

        return_list = d.pop("return_list", UNSET)

        def _parse_extra_notification_text(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        extra_notification_text = _parse_extra_notification_text(d.pop("extra_notification_text", UNSET))

        def _parse_budget_awareness(data: object) -> AgentMapOperationBudgetAwarenessType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                budget_awareness_type_0 = AgentMapOperationBudgetAwarenessType0(data)

                return budget_awareness_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AgentMapOperationBudgetAwarenessType0 | None | Unset, data)

        budget_awareness = _parse_budget_awareness(d.pop("budget_awareness", UNSET))

        def _parse_hard_iteration_cap(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        hard_iteration_cap = _parse_hard_iteration_cap(d.pop("hard_iteration_cap", UNSET))

        def _parse_parallel_tool_calls(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        parallel_tool_calls = _parse_parallel_tool_calls(d.pop("parallel_tool_calls", UNSET))

        def _parse_prompt_style(data: object) -> AgentMapOperationPromptStyleType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                prompt_style_type_0 = AgentMapOperationPromptStyleType0(data)

                return prompt_style_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AgentMapOperationPromptStyleType0 | None | Unset, data)

        prompt_style = _parse_prompt_style(d.pop("prompt_style", UNSET))

        def _parse_extra_task_text(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        extra_task_text = _parse_extra_task_text(d.pop("extra_task_text", UNSET))

        def _parse_tool_description_style(data: object) -> AgentMapOperationToolDescriptionStyleType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tool_description_style_type_0 = AgentMapOperationToolDescriptionStyleType0(data)

                return tool_description_style_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AgentMapOperationToolDescriptionStyleType0 | None | Unset, data)

        tool_description_style = _parse_tool_description_style(d.pop("tool_description_style", UNSET))

        def _parse_agent_harness(data: object) -> ClaudeAgentHarness | None | OpenAiAgentHarness | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                agent_harness_type_0_type_0 = ClaudeAgentHarness.from_dict(data)

                return agent_harness_type_0_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                agent_harness_type_0_type_1 = OpenAiAgentHarness.from_dict(data)

                return agent_harness_type_0_type_1
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ClaudeAgentHarness | None | OpenAiAgentHarness | Unset, data)

        agent_harness = _parse_agent_harness(d.pop("agent_harness", UNSET))

        def _parse_page_reader(data: object) -> LlmPageReader | None | PaginatedPageReader | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                page_reader_type_0_type_0 = LlmPageReader.from_dict(data)

                return page_reader_type_0_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                page_reader_type_0_type_1 = PaginatedPageReader.from_dict(data)

                return page_reader_type_0_type_1
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LlmPageReader | None | PaginatedPageReader | Unset, data)

        page_reader = _parse_page_reader(d.pop("page_reader", UNSET))

        def _parse_mcp_servers(data: object) -> list[McpServerSpec] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                mcp_servers_type_0 = []
                _mcp_servers_type_0 = data
                for mcp_servers_type_0_item_data in _mcp_servers_type_0:
                    mcp_servers_type_0_item = McpServerSpec.from_dict(mcp_servers_type_0_item_data)

                    mcp_servers_type_0.append(mcp_servers_type_0_item)

                return mcp_servers_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[McpServerSpec] | None | Unset, data)

        mcp_servers = _parse_mcp_servers(d.pop("mcp_servers", UNSET))

        def _parse_system_message(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        system_message = _parse_system_message(d.pop("system_message", UNSET))

        def _parse_date_context(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        date_context = _parse_date_context(d.pop("date_context", UNSET))

        def _parse_builtin_tools(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        builtin_tools = _parse_builtin_tools(d.pop("builtin_tools", UNSET))

        agent_map_operation = cls(
            input_=input_,
            task=task,
            session_id=session_id,
            webhook_url=webhook_url,
            response_schema=response_schema,
            llm=llm,
            effort_level=effort_level,
            join_with_input=join_with_input,
            iteration_budget=iteration_budget,
            include_reasoning=include_reasoning,
            include_research=include_research,
            enforce_row_independence=enforce_row_independence,
            document_query_llm=document_query_llm,
            return_list=return_list,
            extra_notification_text=extra_notification_text,
            budget_awareness=budget_awareness,
            hard_iteration_cap=hard_iteration_cap,
            parallel_tool_calls=parallel_tool_calls,
            prompt_style=prompt_style,
            extra_task_text=extra_task_text,
            tool_description_style=tool_description_style,
            agent_harness=agent_harness,
            page_reader=page_reader,
            mcp_servers=mcp_servers,
            system_message=system_message,
            date_context=date_context,
            builtin_tools=builtin_tools,
        )

        agent_map_operation.additional_properties = d
        return agent_map_operation

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
