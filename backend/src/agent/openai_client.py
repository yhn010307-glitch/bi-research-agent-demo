"""OpenAI-compatible transport, following GPT Researcher 3582a684 usage capture."""
from __future__ import annotations

from typing import Any

from src.agent.config import Configuration
from src.agent.llm_gateway import normalize_usage, value_of


class OpenAIClient:
    def __init__(self, api_key: str, model_id: str, api_base: str | None = None):
        self.api_key = api_key
        self.model_id = model_id
        self._api_base = api_base or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        self._client = None
        self._async_client = None
        self.last_usage = normalize_usage(None)
        self._last_usage = self.last_usage
        self.last_response_metadata: dict[str, Any] = {}

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI
            # The shared gateway owns retries; SDK retries must not multiply them.
            self._client = OpenAI(api_key=self.api_key, base_url=self._api_base,
                                  timeout=120.0, max_retries=0)
        return self._client

    def _get_async_client(self):
        if self._async_client is None:
            from openai import AsyncOpenAI
            # Upstream GenericLLMProvider streams asynchronously. Cancellation
            # must reach the HTTP request, including before the first response.
            self._async_client = AsyncOpenAI(api_key=self.api_key, base_url=self._api_base,
                                            timeout=120.0, max_retries=0)
        return self._async_client

    def _capture_usage(self, value: Any) -> None:
        if value is not None:
            self.last_usage = normalize_usage(value)
            self._last_usage = self.last_usage

    def _capture_response_metadata(self, response: Any) -> None:
        """Adapt pinned GenericLLMProvider metadata capture to SDK responses.

        Retain the provider's finish reason, including length/content_filter;
        absence on a later usage-only chunk must not erase earlier metadata.
        """
        metadata = {name: value_of(response, name)
                    for name in ("id", "model", "system_fingerprint")}
        choices = value_of(response, "choices", [])
        if choices:
            metadata["finish_reason"] = value_of(choices[0], "finish_reason")
        self.last_response_metadata.update({k: v for k, v in metadata.items() if v is not None})

    @staticmethod
    def _completion_options(options):
        # Fixed GPT passes provider options to ChatOpenAI's constructor.
        # Its max_completion_tokens alias wins over max_tokens, including None;
        # _default_params omits None before the final SDK request is created.
        prepared = dict(options)
        if "max_tokens" in prepared:
            if "max_completion_tokens" not in prepared:
                prepared["max_completion_tokens"] = prepared["max_tokens"]
            del prepared["max_tokens"]
        if prepared.get("max_completion_tokens") is None:
            prepared.pop("max_completion_tokens", None)
        return prepared

    def call(self, messages: list[dict[str, str]], **options) -> tuple[str, dict[str, int]]:
        self.last_response_metadata = {}
        self.last_usage = normalize_usage(None)
        self._last_usage = self.last_usage
        response = self._get_client().chat.completions.create(
            model=self.model_id, messages=messages, **self._completion_options(options))
        self._capture_response_metadata(response)
        self._capture_usage(value_of(response, "usage"))
        choices = value_of(response, "choices", [])
        text = value_of(value_of(choices[0], "message", {}), "content", "") if choices else ""
        return text or "", dict(self.last_usage)

    async def stream(self, messages: list[dict[str, str]], **options):
        self.last_response_metadata = {}
        self.last_usage = normalize_usage(None)
        self._last_usage = self.last_usage
        client = self._get_async_client()
        sdk_stream = None
        try:
            sdk_stream = await client.chat.completions.create(
                model=self.model_id, messages=messages, stream=True,
                stream_options={"include_usage": True}, **self._completion_options(options))
            async for chunk in sdk_stream:
                self._capture_response_metadata(chunk)
                # Final usage chunks can have no choices or text.
                self._capture_usage(value_of(chunk, "usage"))
                choices = value_of(chunk, "choices", [])
                content = value_of(value_of(choices[0], "delta", {}), "content", "") if choices else ""
                if content:
                    yield content
        finally:
            try:
                if sdk_stream is not None:
                    await sdk_stream.close()
            finally:
                # Close even when cancellation happens inside create(), before
                # an AsyncStream exists. A later call gets a fresh client.
                if self._async_client is client:
                    self._async_client = None
                await client.close()


def build_client(config: Configuration) -> OpenAIClient | None:
    provider = config.llm_provider.strip().lower()
    if provider not in ("dashscope", "openai"):
        raise ValueError(f"Unsupported LLM provider: {config.llm_provider}")
    # Pinned GPT GenericLLMProvider.from_provider('dashscope') chooses the
    # compatible endpoint by provider, independently of the model name.
    if provider == "openai":
        key = config.openai_api_key or ""
        api_base = config.llm_base_url or config.openai_base_url or "https://api.openai.com/v1"
    else:
        key = config.dashscope_api_key or ""
        api_base = config.llm_base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1"
    if not key:
        raise ValueError("A model API key must be provided in Configuration")
    return OpenAIClient(api_key=key, model_id=config.llm_model_id,
                        api_base=api_base)
