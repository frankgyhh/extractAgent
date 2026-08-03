"""Live model composition for worker-side Agent execution."""

from __future__ import annotations

from langchain_deepseek import ChatDeepSeek

from chemextract.core.errors import ConfigurationError
from chemextract.core.settings import Settings


def build_deepseek_chat_model(settings: Settings | None = None) -> ChatDeepSeek:
    """Create the tool-calling DeepSeek model without leaking its credential."""

    resolved = settings or Settings()
    secret = resolved.deepseek_api_key
    if secret is None or not secret.get_secret_value().strip():
        raise ConfigurationError("DEEPSEEK_API_KEY is required for live Agent execution")
    return ChatDeepSeek(
        model=resolved.deepseek_model,
        api_key=secret,
        base_url=resolved.deepseek_base_url,
        temperature=0,
        max_tokens=4_096,
        timeout=60,
        max_retries=2,
        streaming=False,
    )
