"""BI client/ledger interface for the pinned GPT MCP algorithms.

Source: GenericLLMProvider.from_provider(openai/dashscope) uses ChatOpenAI;
MCPResearchSkill uses its bind_tools/ainvoke directly. Those implementations
still own schema conversion, argument parsing and tool-call response handling.
Only the existing instance-local SDK clients and BI usage ledger are adapted.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import time
from types import SimpleNamespace
import uuid

from src.agent.gpt_native_completion import create_chat_completion
from src.agent.llm_gateway import normalize_usage
from .dependencies import bind_dependencies


class _ObservedModel:
    def __init__(self, adapter, model):
        self.adapter = adapter
        self.model = model

    def bind_tools(self, tools):
        # Native LangChain owns the tool schemas and argument parsing.
        return _ObservedModel(self.adapter, self.model.bind_tools(tools))

    async def ainvoke(self, messages):
        owner = self.adapter.researcher
        owner._ensure_db_init()
        owner._ensure_usage_session()
        client = owner._openai_client
        client.last_usage = normalize_usage(None)
        client._last_usage = client.last_usage
        client.last_response_metadata = {}
        started = time.perf_counter()
        usage, error, result = None, None, None
        try:
            result = await self.model.ainvoke(messages)
            usage = result.usage_metadata or result.response_metadata.get("token_usage")
            if usage is not None:
                client._capture_usage(usage)
                owner._record_model_usage(owner.config.llm_model_id, normalize_usage(usage))
            client.last_response_metadata = dict(result.response_metadata)
            return result
        except BaseException as exc:
            error = exc
            # An exception can carry billed usage; never reuse an old call's.
            if usage is None and getattr(exc, "usage", None) is not None:
                usage = exc.usage
                client._capture_usage(usage)
                owner._record_model_usage(owner.config.llm_model_id, normalize_usage(usage))
            raise
        finally:
            self.adapter.record(
                session_id=owner.session_id, tool_name="llm",
                tool_params={"model": owner.config.llm_model_id, "stage": "gpt_tool_execution",
                             "attempt": 1, "usage_known": usage is not None,
                             "error_type": type(error).__name__ if error is not None else None,
                             **(normalize_usage(usage) if usage is not None else {})},
                tool_result={"tool_calls": result.tool_calls,
                             "invalid_tool_calls": result.invalid_tool_calls,
                             "response_metadata": result.response_metadata} if result is not None else None,
                success=error is None,
                error_message=f"{type(error).__name__}: {error}" if error is not None else None,
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
                logical_call_id=uuid.uuid4().hex, attempt_number=1)


class ResearchModelAdapter:
    """Binds one researcher's existing clients; importing it sends nothing."""

    def __init__(self, researcher, *, record=None):
        self.researcher = researcher
        self.record = record or _record
        self._async_client = None

    async def completion(self, **kwargs):
        # The existing bridge owns selector request options, capped attempts
        # and billed usage. Do not introduce a second selector parser/ledger.
        return await create_chat_completion(_bi_researcher=self.researcher, **kwargs)

    def provider_factory(self, provider, **kwargs):
        from langchain_openai import ChatOpenAI

        owner = self.researcher
        if provider != owner.config.llm_provider or provider not in ("openai", "dashscope"):
            raise ValueError("Tool execution must retain the configured BI provider")
        if kwargs.get("model") != owner.config.llm_model_id:
            raise ValueError("Tool execution must retain the configured BI model")
        # Transport ownership stays with the instance-local client; llm_kwargs
        # may tune the model but cannot replace its credentials/client/endpoint.
        if kwargs.pop("max_retries", 0) != 0:
            raise ValueError("Tool execution cannot add SDK retries")
        reserved = {"model_name", "client", "async_client", "root_client", "root_async_client",
                    "api_key", "openai_api_key", "base_url", "openai_api_base",
                    "http_client", "http_async_client"}
        if reserved.intersection(kwargs):
            raise ValueError("Tool options cannot override the bound BI transport or retry policy")
        client = owner._openai_client
        if client is None:
            raise ValueError("An existing OpenAI-compatible BI client is required")
        sdk = client._get_client()
        async_sdk = client._get_async_client()
        self._async_client = async_sdk
        model = ChatOpenAI(
            **kwargs, client=sdk.chat.completions, async_client=async_sdk.chat.completions,
            api_key=client.api_key, base_url=client._api_base, max_retries=0)
        return SimpleNamespace(llm=_ObservedModel(self, model))

    async def aclose(self):
        client = self.researcher._openai_client
        used, self._async_client = self._async_client, None
        if used is not None:
            if client._async_client is used:
                client._async_client = None
            await used.close()


def _record(**kwargs):
    from src.db.database import create_tool_call
    return create_tool_call(**kwargs)


@asynccontextmanager
async def bound_research_models(researcher, *, record=None):
    adapter = ResearchModelAdapter(researcher, record=record)
    try:
        with bind_dependencies(completion=adapter.completion, provider_factory=adapter.provider_factory):
            yield adapter
    finally:
        await adapter.aclose()
