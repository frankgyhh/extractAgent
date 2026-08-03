"""LangChain-compatible MCP tool collection with structured result decoding."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import ClientSession

from chemextract.core.errors import AgentExecutionError


@dataclass(slots=True)
class McpToolSet:
    """Keep one MCP session's tools together and enforce unique tool names."""

    tools: tuple[BaseTool, ...]
    _by_name: dict[str, BaseTool] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._by_name = {tool.name: tool for tool in self.tools}
        if len(self._by_name) != len(self.tools):
            raise ValueError("MCP tool names must be unique")

    @classmethod
    async def from_session(cls, session: ClientSession) -> McpToolSet:
        """Discover and adapt all tools exposed by one initialized MCP session."""

        return cls(tuple(await load_mcp_tools(session)))

    def require(self, name: str) -> BaseTool:
        try:
            return self._by_name[name]
        except KeyError as error:
            raise AgentExecutionError(f"Required MCP tool '{name}' is unavailable") from error

    def select(self, names: set[str]) -> list[BaseTool]:
        """Return an explicitly allow-listed set of tools in discovery order."""

        missing = names.difference(self._by_name)
        if missing:
            raise AgentExecutionError(
                f"Required MCP tools are unavailable: {', '.join(sorted(missing))}"
            )
        return [tool for tool in self.tools if tool.name in names]

    async def call_structured(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Call one adapted MCP tool and decode its structured JSON response."""

        raw_result = await self.require(name).ainvoke(dict(arguments))
        return _decode_tool_result(raw_result, name)


def _decode_tool_result(raw_result: Any, tool_name: str) -> dict[str, Any]:
    if isinstance(raw_result, dict):
        return dict(raw_result)
    if isinstance(raw_result, str):
        return _decode_json_object(raw_result, tool_name)
    if isinstance(raw_result, list):
        for item in raw_result:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    return _decode_json_object(text, tool_name)
    raise AgentExecutionError(f"MCP tool '{tool_name}' returned an unsupported payload")


def _decode_json_object(value: str, tool_name: str) -> dict[str, Any]:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as error:
        raise AgentExecutionError(f"MCP tool '{tool_name}' returned invalid JSON") from error
    if not isinstance(decoded, dict):
        raise AgentExecutionError(f"MCP tool '{tool_name}' did not return a JSON object")
    return decoded
