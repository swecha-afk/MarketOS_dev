import asyncio
import json
from typing import Any, Optional, Protocol
from urllib.parse import quote

import httpx

from app.config import get_settings
from app.services.local_interpreter import INTERPRETER_NAME, interpret_locally


class LLMProviderError(RuntimeError):
    pass


class LLMConfigurationError(LLMProviderError):
    pass


class LLMProviderTimeoutError(LLMProviderError):
    pass


class LLMProvider(Protocol):
    async def generate_json(self, *, system_instruction: str, user_prompt: str) -> str:
        ...


class GeminiProvider:
    def __init__(
        self,
        *,
        api_key: Optional[str],
        model: str,
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._transport = transport

    async def generate_json(self, *, system_instruction: str, user_prompt: str) -> str:
        if not self._api_key:
            raise LLMConfigurationError(
                "Gemini is not configured. Set GEMINI_API_KEY to request an AI interpretation."
            )

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{quote(self.model, safe='')}:generateContent"
        )
        request_body = {
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.1,
            },
        }

        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds,
                    transport=self._transport,
                ) as client:
                    response = await client.post(
                        url,
                        headers={"x-goog-api-key": self._api_key},
                        json=request_body,
                    )
            except httpx.TimeoutException as exc:
                if attempt < self.max_retries:
                    await asyncio.sleep(min(0.2 * (2**attempt), 2.0))
                    continue
                raise LLMProviderTimeoutError("Gemini request timed out") from exc
            except httpx.RequestError as exc:
                if attempt < self.max_retries:
                    await asyncio.sleep(min(0.2 * (2**attempt), 2.0))
                    continue
                raise LLMProviderError("Gemini could not be reached") from exc

            if response.status_code == 429 or response.status_code >= 500:
                if attempt < self.max_retries:
                    await asyncio.sleep(min(0.2 * (2**attempt), 2.0))
                    continue
                raise LLMProviderError(
                    f"Gemini returned a retryable HTTP error ({response.status_code})"
                )
            if response.is_error:
                raise LLMProviderError(
                    f"Gemini rejected the interpretation request ({response.status_code})"
                )

            try:
                body = response.json()
                return body["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise LLMProviderError("Gemini returned an unexpected response shape") from exc

        raise LLMProviderError("Gemini request failed after retries")


class MockLLMProvider:
    def __init__(self, response: str) -> None:
        self.response = response
        self.calls: list[dict[str, str]] = []

    async def generate_json(self, *, system_instruction: str, user_prompt: str) -> str:
        self.calls.append(
            {"system_instruction": system_instruction, "user_prompt": user_prompt}
        )
        return self.response


class LocalRulesProvider:
    """Built-in interpreter used when no external model is configured."""

    name = INTERPRETER_NAME

    def interpret(self, question: str, context: dict[str, Any]) -> str:
        return json.dumps(interpret_locally(question, context))

    async def generate_json(self, *, system_instruction: str, user_prompt: str) -> str:
        raise LLMConfigurationError("The built-in interpreter only interprets investigation questions.")


def provider_name(provider: LLMProvider) -> str:
    if isinstance(provider, GeminiProvider):
        return provider.model
    return getattr(provider, "name", type(provider).__name__)


def get_llm_provider() -> LLMProvider:
    settings = get_settings()
    if settings.llm_provider == "rules" or (settings.llm_provider == "auto" and settings.gemini_api_key is None):
        return LocalRulesProvider()
    if settings.llm_provider not in ("auto", "gemini"):
        raise LLMConfigurationError(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")
    api_key = (
        settings.gemini_api_key.get_secret_value()
        if settings.gemini_api_key is not None
        else None
    )
    return GeminiProvider(
        api_key=api_key,
        model=settings.gemini_model,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )
