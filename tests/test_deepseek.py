"""Tests for the DeepSeek JSON transport boundary."""

from __future__ import annotations

import json
import unittest

import httpx

from chemextract.core import Settings
from chemextract.core.errors import AgentExecutionError, ConfigurationError
from chemextract.llm import DeepSeekClientConfig, DeepSeekJsonClient


def success_response(content: str = '{"status":"ok"}') -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": content},
                }
            ]
        },
    )


class DeepSeekClientConfigTests(unittest.TestCase):
    def test_invalid_config_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            DeepSeekClientConfig(base_url="ftp://invalid")
        with self.assertRaises(ValueError):
            DeepSeekClientConfig(max_retries=-1)
        with self.assertRaises(ValueError):
            DeepSeekClientConfig(max_tokens=100)


class DeepSeekJsonClientTests(unittest.TestCase):
    def test_request_uses_current_model_and_json_output(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return success_response()

        transport_client = httpx.Client(transport=httpx.MockTransport(handler))
        client = DeepSeekJsonClient(api_key="secret-test-key", client=transport_client)

        result = client.complete_json(system_prompt="Return JSON", user_prompt="plan")

        self.assertEqual(result, {"status": "ok"})
        body = json.loads(captured[0].content)
        self.assertEqual(body["model"], "deepseek-v4-flash")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual(captured[0].headers["authorization"], "Bearer secret-test-key")

    def test_retriable_status_and_empty_content_are_retried(self) -> None:
        responses = [
            httpx.Response(503),
            success_response(""),
            success_response('{"attempt":3}'),
        ]
        delays: list[float] = []

        def handler(_: httpx.Request) -> httpx.Response:
            return responses.pop(0)

        client = DeepSeekJsonClient(
            api_key="key",
            config=DeepSeekClientConfig(max_retries=2, retry_backoff_seconds=0.1),
            client=httpx.Client(transport=httpx.MockTransport(handler)),
            sleep=delays.append,
        )

        self.assertEqual(
            client.complete_json(system_prompt="JSON", user_prompt="task"),
            {"attempt": 3},
        )
        self.assertEqual(delays, [0.1, 0.2])

    def test_malformed_and_non_retriable_responses_raise_domain_error(self) -> None:
        bad_json = DeepSeekJsonClient(
            api_key="key",
            config=DeepSeekClientConfig(max_retries=0),
            client=httpx.Client(transport=httpx.MockTransport(lambda _: success_response("no"))),
        )
        with self.assertRaises(AgentExecutionError):
            bad_json.complete_json(system_prompt="JSON", user_prompt="task")

        unauthorized = DeepSeekJsonClient(
            api_key="key",
            client=httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(401))),
        )
        with self.assertRaises(AgentExecutionError):
            unauthorized.complete_json(system_prompt="JSON", user_prompt="task")

    def test_missing_key_is_rejected_without_network_call(self) -> None:
        with self.assertRaises(ConfigurationError):
            DeepSeekJsonClient(api_key="")
        settings = Settings(_env_file=None, DEEPSEEK_API_KEY="")
        with self.assertRaises(ConfigurationError):
            DeepSeekJsonClient.from_settings(settings)


if __name__ == "__main__":
    unittest.main()
