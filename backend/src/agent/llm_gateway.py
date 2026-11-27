"""Model boundary adapted from GPT Researcher 3582a684.

Source: utils/llm.py:create_chat_completion and
llm_provider/generic/base.py:_capture_response_metadata/stream_response.
No package installation, database access or provider failover occurs here.
"""
from __future__ import annotations

from contextlib import aclosing, contextmanager
from contextvars import ContextVar
import json
import re
import time
from typing import Any, Callable

from src.agent.retry import is_retryable_error


class LLMResponseError(ValueError):
    """The provider returned invalid structured output."""


class EmptyLLMResponseError(LLMResponseError):
    pass


def value_of(value: Any, name: str, default: Any = None) -> Any:
    return value.get(name, default) if isinstance(value, dict) else getattr(value, name, default)


def normalize_usage(usage: Any) -> dict[str, int]:
    """Keep provider token counts; never substitute character counts."""
    def count(*names: str) -> int:
        for name in names:
            value = value_of(usage, name)
            if value is not None:
                try:
                    return max(0, int(value))
                except (TypeError, ValueError):
                    return 0
        return 0
    incoming = count("input_tokens", "prompt_tokens")
    outgoing = count("output_tokens", "completion_tokens")
    return {"input_tokens": incoming, "output_tokens": outgoing,
            "total_tokens": count("total_tokens") or incoming + outgoing}


def parse_json_response(raw: str, *, expected_type: type = dict,
                        required_keys: tuple[str, ...] = (), validator=None) -> Any:
    """Parse complete JSON and preserve parser errors as explicit failures."""
    if not isinstance(raw, str) or not raw.strip():
        raise EmptyLLMResponseError("Empty response from LLM provider")
    text = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1)
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise LLMResponseError("LLM returned invalid JSON") from exc
    if not isinstance(parsed, expected_type):
        raise LLMResponseError(f"LLM JSON must be {expected_type.__name__}")
    if required_keys and (not isinstance(parsed, dict) or any(k not in parsed for k in required_keys)):
        raise LLMResponseError("LLM JSON is missing required fields")
    if validator is not None:
        try:
            validated = validator(parsed)
        except (ValueError, TypeError, KeyError) as exc:
            raise LLMResponseError("LLM JSON failed schema validation") from exc
        if validated is False or validated is None:
            raise LLMResponseError("LLM JSON failed schema validation")
        return parsed if validated is True else validated
    return parsed


_usage_recorder: ContextVar[Callable | None] = ContextVar("llm_usage_recorder", default=None)


@contextmanager
def usage_recording(recorder: Callable[[str, dict[str, int]], None]):
    """Bind the upstream cost-callback equivalent to one request context."""
    token = _usage_recorder.set(recorder)
    try:
        yield
    finally:
        _usage_recorder.reset(token)


class LLMGateway:
    """Capped retries for complete requests; streamed requests get one attempt."""
    def __init__(self, transport: Any, *, model_id: str = "", max_attempts: int = 3,
                 initial_delay: float = 1.0, max_delay: float = 8.0,
                 usage_callback: Callable[[dict[str, int]], None] | None = None,
                 attempt_callback: Callable[[dict[str, Any]], None] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if not 1 <= max_attempts <= 10:
            raise ValueError("max_attempts must be between 1 and 10")
        if initial_delay < 0 or max_delay < 0:
            raise ValueError("Retry delays must be non-negative")
        self.transport = transport
        self.model_id = model_id
        self.max_attempts = max_attempts
        self.initial_delay = initial_delay
        self.max_delay = max_delay
        self.usage_callback = usage_callback
        self.attempt_callback = attempt_callback
        self.sleep = sleep
        self.last_usage = normalize_usage(None)
        self.attempts = 0

    def _capture_usage(self, usage: Any) -> dict[str, int]:
        self.last_usage = normalize_usage(usage)
        if self.usage_callback:
            self.usage_callback(dict(self.last_usage))
        else:
            recorder = _usage_recorder.get()
            if recorder:
                recorder(self.model_id, dict(self.last_usage))
        return dict(self.last_usage)

    def _attempt(self, attempt: int, *, error=None, retry=False, duration_ms=None, outcome=None):
        if self.attempt_callback:
            info = {"attempt": attempt, "max_attempts": self.max_attempts,
                    "error": error, "retry": retry, "duration_ms": duration_ms}
            if outcome is not None:
                info["outcome"] = outcome
            self.attempt_callback(info)

    def call(self, messages: list[dict[str, str]], **options: Any) -> tuple[str, dict[str, int]]:
        if not messages:
            raise ValueError("messages cannot be empty")
        for attempt in range(1, self.max_attempts + 1):
            self.attempts = attempt
            started = time.perf_counter()
            try:
                text, usage = self.transport.call(messages=messages, **options)
            except Exception as exc:
                duration_ms = max(0, int((time.perf_counter() - started) * 1000))
                # Some native provider failures still return billed usage.
                # Only explicit response metadata counts; never reuse stale usage.
                if getattr(exc, "usage", None) is not None:
                    self._capture_usage(exc.usage)
                retry = attempt < self.max_attempts and is_retryable_error(exc)
                self._attempt(attempt, error=exc, retry=retry, duration_ms=duration_ms)
                if not retry:
                    raise
            except BaseException as exc:
                # Upstream cancellation/control exceptions still propagate;
                # observe the adapter attempt without claiming HTTP was sent.
                duration_ms = max(0, int((time.perf_counter() - started) * 1000))
                try:
                    self._attempt(attempt, error=exc, retry=False, duration_ms=duration_ms,
                                  outcome="interrupted")
                finally:
                    raise exc
            else:
                duration_ms = max(0, int((time.perf_counter() - started) * 1000))
                # A returned empty response can still incur provider usage.
                normalized = self._capture_usage(usage)
                if isinstance(text, str) and text.strip():
                    self._attempt(attempt, duration_ms=duration_ms)
                    return text, normalized
                error = EmptyLLMResponseError("Empty response from LLM provider")
                self._attempt(attempt, error=error, retry=attempt < self.max_attempts,
                              duration_ms=duration_ms)
                if attempt == self.max_attempts:
                    raise error
            self.sleep(min(self.initial_delay * (2 ** (attempt - 1)), self.max_delay))
        raise RuntimeError("LLM retry loop exhausted")

    def call_json(self, messages, *, expected_type: type = dict,
                  required_keys: tuple[str, ...] = (), validator=None, **options) -> Any:
        raw, _ = self.call(messages, **options)
        return parse_json_response(raw, expected_type=expected_type,
                                   required_keys=required_keys, validator=validator)

    async def stream(self, messages, **options):
        if not messages:
            raise ValueError("messages cannot be empty")
        self.attempts = 1
        has_text = False
        try:
            async with aclosing(self.transport.stream(messages, **options)) as response:
                async for content in response:
                    if content:
                        has_text = True
                        yield content
        finally:
            self._capture_usage(getattr(self.transport, "last_usage",
                                        getattr(self.transport, "_last_usage", None)))
        if not has_text:
            raise EmptyLLMResponseError("Empty response from LLM provider")


class DashScopeClient:
    """Native transport for the existing DashScope provider."""
    def __init__(self, api_key: str | None, model_id: str):
        self.api_key = api_key
        self.model_id = model_id
        self.last_usage = normalize_usage(None)
        self.last_response_metadata: dict[str, Any] = {}

    def _request(self, messages, **options):
        from dashscope import Generation
        return Generation.call(model=self.model_id, api_key=self.api_key,
                               messages=messages, result_format="message", **options)

    def _read(self, response):
        request_id = value_of(response, "request_id")
        if request_id is not None:
            self.last_response_metadata["request_id"] = request_id
        usage = value_of(response, "usage")
        if usage is not None:
            self.last_usage = normalize_usage(usage)
        status = value_of(response, "status_code", 200)
        if status != 200:
            error = RuntimeError(f"Model request failed ({status}): {value_of(response, 'message', '')}")
            error.status_code = status
            error.usage = dict(self.last_usage)
            raise error
        choices = value_of(value_of(response, "output", {}), "choices", [])
        if choices:
            finish_reason = value_of(choices[0], "finish_reason")
            if finish_reason is not None:
                self.last_response_metadata["finish_reason"] = finish_reason
        return (value_of(value_of(choices[0], "message", {}), "content", "") or "") if choices else ""

    def call(self, messages, **options):
        self.last_response_metadata = {}
        self.last_usage = normalize_usage(None)
        text = self._read(self._request(messages, **options))
        return text, dict(self.last_usage)

    async def stream(self, messages, **options):
        # GenericLLMProvider.from_provider('dashscope') also uses the
        # OpenAI-compatible asynchronous transport. Keep native sync calls for
        # legacy model compatibility, without detached streaming workers.
        from src.agent.openai_client import OpenAIClient
        self.last_usage = normalize_usage(None)
        self.last_response_metadata = {}
        client = OpenAIClient(self.api_key or "", self.model_id,
                              "https://dashscope.aliyuncs.com/compatible-mode/v1")
        try:
            async with aclosing(client.stream(messages, **options)) as response:
                async for token in response:
                    yield token
        finally:
            self.last_usage = dict(client.last_usage)
            self.last_response_metadata = dict(getattr(client, "last_response_metadata", {}))


def build_gateway(config, *, transport=None, usage_callback=None, attempt_callback=None) -> LLMGateway:
    if transport is None:
        from src.agent.openai_client import build_client
        transport = build_client(config)
        if transport is None:
            transport = DashScopeClient(config.dashscope_api_key, config.llm_model_id)
    return LLMGateway(transport, model_id=config.llm_model_id,
                      max_attempts=getattr(config, "llm_max_attempts", 3),
                      usage_callback=usage_callback, attempt_callback=attempt_callback)
