"""Live DeepSeek + MCP composition behind one checkpointable worker port."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from langchain_mcp_adapters.client import MultiServerMCPClient

from chemextract.agent import FieldReActRunner, McpToolSet, ReActBudget, build_workflow
from chemextract.agent.runtime import build_deepseek_chat_model
from chemextract.core.errors import AgentExecutionError
from chemextract.core.settings import Settings
from chemextract.llm import DeepSeekJsonClient, TaskPlanner
from chemextract.schemas import AgentState

CheckpointCallback = Callable[[AgentState], Awaitable[None]]


class LiveAgentRunner:
    """Execute LangGraph while publishing every node value as a checkpoint."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or Settings()

    async def execute(
        self,
        initial_state: AgentState,
        *,
        checkpoint: CheckpointCallback,
    ) -> AgentState:
        client = MultiServerMCPClient(
            {
                "chemextract": {
                    "transport": "streamable_http",
                    "url": self._settings.mcp_server_url,
                }
            }
        )
        tools = McpToolSet(tuple(await client.get_tools(server_name="chemextract")))
        planner_client = DeepSeekJsonClient.from_settings(self._settings)
        try:
            workflow = build_workflow(
                planner=TaskPlanner(planner_client),
                field_runner=FieldReActRunner(
                    model=build_deepseek_chat_model(self._settings),
                    tools=tools,
                    budget=ReActBudget(
                        max_mcp_tool_calls=(self._settings.agent_max_mcp_tool_calls_per_field),
                        max_model_turns=self._settings.agent_max_model_turns_per_field,
                    ),
                ),
                tools=tools,
                max_parallel_fields=self._settings.agent_max_parallel_fields,
            )
            latest: AgentState | None = None
            async for raw_state in workflow.astream(initial_state, stream_mode="values"):
                latest = AgentState.model_validate(raw_state)
                await checkpoint(latest)
            if latest is None:
                raise AgentExecutionError("LangGraph produced no task state")
            return latest
        finally:
            planner_client.close()
