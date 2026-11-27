"""BI interfaces around unchanged GPT ReviewerAgent / ReviserAgent.

Only message, instance-config, output-protocol and failure-status adaptation.
Native helper owns JSON repair; native roles own prompts and review decisions.
Existing _call_llm owns retries and billed usage. No extra provider or ledger.
"""
from __future__ import annotations

import asyncio
import copy
import time
from types import SimpleNamespace

from langchain_community.adapters.openai import convert_message_to_dict

from src.agent.gpt_native_completion import create_chat_completion
from src.agent.llm_gateway import EmptyLLMResponseError, LLMResponseError
from .dependencies import bind_dependencies
from .reviewer import ReviewerAgent
from .reviser import ReviserAgent


class ReviewRoleError(LLMResponseError):
    """A failed review role must never be interpreted as native acceptance."""


def _has_guidelines(task):
    raw = task.get("guidelines") or []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    return any(g is not None and str(g).strip() for g in raw)


def _valid_draft(draft):
    # Native revision format is a dict; publisher also accepts a plain string.
    # Do not require a particular title, chapter count, length or prose format.
    if isinstance(draft, str):
        return bool(draft.strip())
    return (isinstance(draft, dict) and bool(draft)
            and all(isinstance(v, str) and v.strip() for v in draft.values()))


class ReviewRoles:
    """One researcher instance's role calls; research flow hookup is stage 3.3.

    `calls` is a request-local transcript, not a second billed-usage or actual
    business-tool ledger. completion_dispatches counts bridge calls, not HTTP
    attempts; retries, if configured, remain owned by the existing gateway.
    """

    def __init__(self, researcher):
        self.researcher = researcher
        self.calls = []

    async def review(self, draft_state):
        return await self._run("reviewer", draft_state)

    async def revise(self, draft_state):
        return await self._run("reviser", draft_state)

    async def _run(self, role, draft_state):
        owner, task = self.researcher, draft_state.get("task") or {}
        if task.get("model") != owner.config.llm_model_id:
            raise ValueError("Review task must retain the configured BI model")
        state = draft_state
        skipped = role == "reviewer" and (
            not task.get("follow_guidelines") or not _has_guidelines(task))
        if skipped and task.get("follow_guidelines"):
            # No requirements: native skip branch, with the caller state intact.
            state = {**draft_state, "task": {**task, "follow_guidelines": False}}
        options = copy.deepcopy(owner.config.llm_kwargs)
        if role == "reviser":
            # GPT's documented kwargs override, using BI's existing report cap.
            # Explicit caller max_tokens/max_completion_tokens still win.
            options.setdefault("max_tokens", owner.config.report_max_tokens)
        cfg = SimpleNamespace(smart_llm_provider=owner.config.llm_provider, llm_kwargs=options)
        entry = {"role": role, "model": owner.config.llm_model_id,
                 "status": "running", "completion_dispatches": 0,
                 "gateway_max_attempts": owner.config.llm_max_attempts}
        self.calls.append(entry)
        started, failure = time.perf_counter(), []

        async def completion(**kwargs):
            entry["completion_dispatches"] += 1
            kwargs["messages"] = [convert_message_to_dict(m) for m in kwargs["messages"]]
            entry["messages"] = copy.deepcopy(kwargs["messages"])
            entry["requested_options"] = {"temperature": kwargs["temperature"],
                "default_max_tokens": 4000,
                "overrides": {k: copy.deepcopy(v) for k, v in options.items()
                    if k in ("temperature", "max_tokens", "max_completion_tokens", "seed", "reasoning_effort")}}
            client = getattr(owner, "_openai_client", None)
            if client is not None:
                client.last_response_metadata = {}
            try:
                text = await create_chat_completion(_bi_researcher=owner, **kwargs)
                entry["raw_response"] = text
                entry["response_metadata"] = copy.deepcopy(
                    getattr(client, "last_response_metadata", {}))
                entry["response_metadata_available"] = client is not None
                if not isinstance(text, str) or not text.strip():
                    raise EmptyLLMResponseError("Empty review role response")
                if entry["response_metadata"].get("finish_reason") not in (None, "stop"):
                    raise LLMResponseError("Review role response did not finish normally")
                entry["response_validated"] = True
                return text
            except BaseException as exc:
                failure.append(exc)
                raise

        try:
            with bind_dependencies(config=cfg, completion=completion, on_error=failure.append):
                native = ReviewerAgent() if role == "reviewer" else ReviserAgent()
                result = await native.run(state)
            # Native helper catches Exception and implicitly returns None.
            # Inspect the transport status before trusting any native output.
            if failure:
                raise ReviewRoleError("Native review helper caught a failed model call") from failure[0]
            if not skipped and not entry.get("response_validated"):
                raise ReviewRoleError("Native review helper did not complete the model response")
            if skipped:
                entry["status"] = "skipped"
                entry["skip_reason"] = "disabled" if not task.get("follow_guidelines") else "no_guidelines"
            elif role == "reviewer":
                entry["status"] = "accepted" if result["review"] is None else "feedback"
            else:
                if not _valid_draft(result.get("draft")):
                    raise ReviewRoleError("Native revision did not return a nonempty text draft")
                entry["status"] = "revised"
            entry["result"] = copy.deepcopy(result)
            return result
        except BaseException as exc:
            entry["status"] = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
            cause = failure[0] if failure else exc
            entry["error_type"], entry["error"] = type(cause).__name__, str(cause)
            if isinstance(exc, Exception) and not isinstance(exc, ReviewRoleError):
                raise ReviewRoleError("Native review role returned a failed or invalid response") from cause
            raise
        finally:
            entry["duration_ms"] = max(0, int((time.perf_counter() - started) * 1000))
