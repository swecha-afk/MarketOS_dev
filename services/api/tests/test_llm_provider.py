import asyncio
import httpx
import pytest

from app.config import Settings
from app.services.llm_provider import (
    GeminiProvider,
    LLMConfigurationError,
    LLMProviderError,
    LLMProviderTimeoutError,
    MockLLMProvider,
    get_llm_provider,
)


def test_gemini_provider_sends_key_in_header_and_extracts_json_text():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models/gemini-test:generateContent")
        assert request.headers["x-goog-api-key"] == "test-key-not-for-logs"
        assert "test-key-not-for-logs" not in str(request.url)
        body = __import__("json").loads(request.content)
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"objective":"test"}'}]}}]},
        )

    provider = GeminiProvider(
        api_key="test-key-not-for-logs",
        model="gemini-test",
        transport=httpx.MockTransport(handler),
    )
    response = asyncio.run(
        provider.generate_json(system_instruction="system", user_prompt="question")
    )
    assert response == '{"objective":"test"}'


def test_gemini_provider_requires_credentials_only_when_called():
    provider = GeminiProvider(api_key=None, model="gemini-test")

    with pytest.raises(LLMConfigurationError, match="Set GEMINI_API_KEY"):
        asyncio.run(provider.generate_json(system_instruction="system", user_prompt="question"))


def test_gemini_provider_retries_retryable_server_errors():
    statuses = iter([503, 200])

    async def handler(_request: httpx.Request) -> httpx.Response:
        status_code = next(statuses)
        if status_code == 503:
            return httpx.Response(status_code)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "{}"}]}}]},
        )

    provider = GeminiProvider(
        api_key="test-key",
        model="gemini-test",
        max_retries=1,
        transport=httpx.MockTransport(handler),
    )
    response = asyncio.run(provider.generate_json(system_instruction="s", user_prompt="u"))
    assert response == "{}"


def test_gemini_provider_surfaces_timeouts_and_non_retryable_failures():
    async def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    timeout_provider = GeminiProvider(
        api_key="test-key",
        model="gemini-test",
        max_retries=0,
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(LLMProviderTimeoutError, match="timed out"):
        asyncio.run(timeout_provider.generate_json(system_instruction="s", user_prompt="u"))

    async def failure_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "provider details"}})

    failing_provider = GeminiProvider(
        api_key="test-key",
        model="gemini-test",
        max_retries=2,
        transport=httpx.MockTransport(failure_handler),
    )
    with pytest.raises(LLMProviderError, match="rejected"):
        asyncio.run(failing_provider.generate_json(system_instruction="s", user_prompt="u"))


def test_mock_provider_records_prompt_without_network_access():
    provider = MockLLMProvider('{"objective":"test"}')
    response = asyncio.run(
        provider.generate_json(system_instruction="system", user_prompt="prompt")
    )
    assert response == '{"objective":"test"}'
    assert provider.calls == [{"system_instruction": "system", "user_prompt": "prompt"}]


def test_gemini_settings_are_optional_and_secret_value_is_redacted(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    settings = Settings(
        _env_file=None,
        GEMINI_API_KEY="test-secret",
        GEMINI_MODEL="gemini-test",
    )

    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "test-secret"
    assert "test-secret" not in repr(settings.gemini_api_key)
    assert settings.gemini_model == "gemini-test"
    assert Settings(_env_file=None).gemini_api_key is None


def test_provider_factory_reads_secret_and_model_from_environment(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("GEMINI_API_KEY", "environment-test-key")
    monkeypatch.setenv("GEMINI_MODEL", "environment-test-model")
    get_settings.cache_clear()
    try:
        provider = get_llm_provider()
    finally:
        get_settings.cache_clear()

    assert isinstance(provider, GeminiProvider)
    assert provider._api_key == "environment-test-key"
    assert provider.model == "environment-test-model"
