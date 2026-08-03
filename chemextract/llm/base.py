"""Model-independent structured completion boundary."""

from __future__ import annotations

from typing import Any, Protocol


class JsonCompletionClient(Protocol):
    """Generate one JSON object from system and user prompts."""

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        """Return a decoded JSON object or raise a domain exception."""
        ...
