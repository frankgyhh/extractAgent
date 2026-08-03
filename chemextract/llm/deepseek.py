"""Reliable DeepSeek JSON completion client for worker-side LLM calls."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from chemextract.core.errors import AgentExecutionError, ConfigurationError
from chemextract.core.settings import Settings

_RETRIABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class DeepSeekClientConfig:
    """Explicit network, model, and retry policy for DeepSeek calls."""

    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-v4-flash"
    timeout_seconds: float = 60.0
    max_retries: int = 2
    retry_backoff_seconds: float = 0.5
    max_tokens: int = 4_096
    temperature: float = 0.0

    def __post_init__(self) -> None:
        if not self.base_url.startswith(("https://", "http://")):
            raise ValueError("DeepSeek base_url must be HTTP(S)")
        if not self.model.strip():
            raise ValueError("DeepSeek model cannot be empty")
        if self.timeout_seconds <= 0:
            raise ValueError("DeepSeek timeout must be positive")
        if self.max_retries < 0:
            raise ValueError("DeepSeek max_retries cannot be negative")
        if self.retry_backoff_seconds < 0:
            raise ValueError("DeepSeek retry backoff cannot be negative")
        if self.max_tokens < 256:
            raise ValueError("DeepSeek max_tokens must be at least 256")
        if not 0 <= self.temperature <= 2:
            raise ValueError("DeepSeek temperature must be between 0 and 2")

    @property
    def chat_completions_url(self) -> str:
        return f"{self.base_url.rstrip('/')}/chat/completions"


class DeepSeekJsonClient:
    """Call DeepSeek JSON Output without exposing credentials to other layers."""

    def __init__(
        self,
        *,
        api_key: str,
        config: DeepSeekClientConfig | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key.strip():
            raise ConfigurationError("DEEPSEEK_API_KEY is required for live model calls")
        self._api_key = api_key
        self._config = config or DeepSeekClientConfig()
        self._client = client or httpx.Client(timeout=self._config.timeout_seconds)
        self._owns_client = client is None
        self._sleep = sleep

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        client: httpx.Client | None = None,
    ) -> DeepSeekJsonClient:
        secret = settings.deepseek_api_key
        api_key = secret.get_secret_value() if secret is not None else ""
        return cls(
            api_key=api_key,
            config=DeepSeekClientConfig(
                base_url=settings.deepseek_base_url,
                model=settings.deepseek_model,
            ),
            client=client,
        )

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        """Return one validated-at-transport JSON object with bounded retries."""

        payload = {
            "model": self._config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_tokens,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        last_error: Exception | None = None
        for attempt in range(self._config.max_retries + 1):
            try:
                response = self._client.post(
                    self._config.chat_completions_url,
                    headers=headers,
                    json=payload,
                    timeout=self._config.timeout_seconds,
                )
            except (httpx.TimeoutException, httpx.NetworkError) as error:
                last_error = error
                if attempt < self._config.max_retries:
                    self._backoff(attempt)
                    continue
                raise AgentExecutionError("DeepSeek request failed after retries") from error

            if response.status_code in _RETRIABLE_STATUS_CODES:
                last_error = AgentExecutionError(
                    f"DeepSeek returned retriable HTTP {response.status_code}"
                )
                if attempt < self._config.max_retries:
                    self._backoff(attempt)
                    continue
                raise last_error
            if not response.is_success:
                raise AgentExecutionError(
                    f"DeepSeek returned non-retriable HTTP {response.status_code}"
                )

            try:
                result = self._decode_response(response)
            except AgentExecutionError as error:
                last_error = error
                if attempt < self._config.max_retries:
                    self._backoff(attempt)
                    continue
                raise
            return result
        raise AgentExecutionError("DeepSeek request failed") from last_error

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> DeepSeekJsonClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _backoff(self, attempt: int) -> None:
        self._sleep(self._config.retry_backoff_seconds * (2**attempt))

    @staticmethod
    def _decode_response(response: httpx.Response) -> dict[str, Any]:
        try:
            envelope = response.json()
            choice = envelope["choices"][0]
            finish_reason = choice["finish_reason"]
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise AgentExecutionError("DeepSeek returned an invalid response envelope") from error
        if finish_reason == "length":
            raise AgentExecutionError("DeepSeek JSON output was truncated")
        if finish_reason not in {"stop", None}:
            raise AgentExecutionError(f"DeepSeek stopped with reason '{finish_reason}'")
        if not isinstance(content, str) or not content.strip():
            raise AgentExecutionError("DeepSeek returned empty JSON content")
        try:
            decoded = json.loads(content)
        except json.JSONDecodeError as error:
            raise AgentExecutionError("DeepSeek returned malformed JSON content") from error
        if not isinstance(decoded, dict):
            raise AgentExecutionError("DeepSeek JSON content must be an object")
        return decoded
