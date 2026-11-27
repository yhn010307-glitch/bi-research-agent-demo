"""BI transport bridge for pinned GPT Researcher 3582a684 native actions.

The role-selection algorithm and JSON recovery live in gpt_agent_creator.
This bridge maps its request to the same configured BI model and existing
usage/failure ledger. Retry limits remain the explicit BI gateway budget,
not the upstream utility's default ten attempts. No model failover occurs.
"""
from __future__ import annotations

import asyncio
import json
import os


# GPT 3582a684 llm_provider/generic/base.py, unchanged model classifications.
NO_SUPPORT_TEMPERATURE_MODELS = [
    "deepseek/deepseek-reasoner",
    "o1-mini",
    "o1-mini-2024-09-12",
    "o1",
    "o1-2024-12-17",
    "o3-mini",
    "o3-mini-2025-01-31",
    "o1-preview",
    "o3",
    "o3-2025-04-16",
    "o4-mini",
    "o4-mini-2025-04-16",
    "gpt-5",
    "gpt-5-mini",
    "gpt-5-nano",
    "gpt-5.4",
    "gpt-5.4-mini",
    "gpt-5.4-nano",
    "gpt-5.4-pro",
    "gpt-5.5",
    "gpt-5.5-pro",
    "claude-sonnet-4-5",
    "claude-sonnet-4-5-20250929",
    "claude-sonnet-4-6",
    "claude-opus-4-5",
    "claude-opus-4-6",
    "claude-opus-4-7",
    "claude-haiku-4-5",
    "claude-haiku-4-5-20251001",
]
SUPPORT_REASONING_EFFORT_MODELS = [
    "o3-mini",
    "o3-mini-2025-01-31",
    "o3",
    "o3-2025-04-16",
    "o4-mini",
    "o4-mini-2025-04-16",
    "gpt-5.4",
    "gpt-5.4-mini",
    "gpt-5.4-nano",
    "gpt-5.4-pro",
    "gpt-5.5",
    "gpt-5.5-pro",
]


async def create_chat_completion(
    messages,
    model=None,
    temperature=0.4,
    max_tokens=4000,
    llm_provider=None,
    stream=False,
    websocket=None,
    llm_kwargs=None,
    cost_callback=None,
    reasoning_effort="medium",
    **kwargs,
):
    """Adapt the native selector's raw completion without a second parser.

    The private researcher reference is consumed here and never reaches HTTP.
    BI's _call_llm owns billed usage and attempt recording; the upstream cost
    callback is not invoked again because that would count one request twice.
    """
    researcher = kwargs.pop("_bi_researcher")
    if model is None:
        raise ValueError("Model cannot be None")
    if max_tokens is not None and max_tokens > 200_000:
        raise ValueError("max_tokens exceeds the pinned GPT output sanity limit")
    if model != researcher.config.llm_model_id or llm_provider != researcher.config.llm_provider:
        raise ValueError("Native action must use the configured BI model and provider")
    # Native utils/llm.py applies provider defaults first, then llm_kwargs.
    options = {"temperature": None if model in NO_SUPPORT_TEMPERATURE_MODELS else temperature,
               "max_tokens": max_tokens}
    if model in SUPPORT_REASONING_EFFORT_MODELS:
        options["reasoning_effort"] = reasoning_effort
    if llm_kwargs:
        options.update(llm_kwargs)
    elif os.environ.get("LLM_KWARGS"):
        try:
            options.update(json.loads(os.environ["LLM_KWARGS"]))
        except json.JSONDecodeError:
            pass
    options.update(kwargs)
    # A single model is an explicit BI experiment boundary. Native caller
    # overrides may tune this model, but cannot silently select another one.
    if options.pop("model", model) != model:
        raise ValueError("Native options cannot switch the configured BI model")
    prompt = messages[-1]["content"]
    system = messages[0]["content"] if messages[0]["role"] == "system" else ""
    if stream:
        # Native actions already run in an async loop. The synchronous BI
        # collector owns its own stream loop, so run it in a worker thread.
        # _call_llm remains the only usage/attempt ledger owner. Each streamed
        # action request is one gateway attempt; the native action owns its
        # same-model fallback. Cancelling this await cannot kill that thread.
        text, _ = await asyncio.to_thread(researcher._call_llm, prompt,
                                         system=system, stream=True, **options)
    else:
        text, _ = researcher._call_llm(prompt, system=system, stream=False, **options)
    return text
