"""Chat LLM 调用模块 - Stage 8 记忆系统.

提供带有记忆上下文注入的 LLM 聊天调用。
上下文注入优先级：
1. 研究报告（reports 表 + research_memories type=research）
2. 相关研究记忆摘要
3. 近期对话历史（6-10 条）
4. 无上下文时给出提示性回答（而非默认兜底）
"""

from __future__ import annotations

import logging
import time
from contextlib import aclosing
from typing import Any, AsyncIterator

from src.agent.pricing import calc_cost_cny
from src.agent.config import Configuration
from src.db.database import (
    create_chat_message,
    search_research_memories,
    get_research_memories,
    get_chat_messages,
    get_report_by_session,
    get_working_memories,
    update_session_tokens,
)

logger = logging.getLogger(__name__)


def get_session_topic(session_id: str) -> str:
    """获取会话的研究主题"""
    from src.db.models_db import SessionDB
    from sqlmodel import select
    from src.db.database import get_session as db_session

    with db_session() as session:
        stmt = select(SessionDB).where(SessionDB.id == session_id)
        session_db = session.exec(stmt).first()
        if session_db:
            return session_db.topic or ""
    return ""


def get_relevant_context(session_id: str, query: str, config=None) -> dict[str, Any]:
    """Follow upstream ChatAgentWithMemory._retrieve_context and chat history.

    The current report uses the same selector as research. Report retrieval
    failures fall back to that report; only this session's memories are eligible.
    """
    from src.agent.context_manager import select_context
    if not session_id:
        raise ValueError("session_id cannot be empty")
    topic = get_session_topic(session_id)
    pages = []
    sources = []
    report = get_report_by_session(session_id)
    report_text = str(getattr(report, "content", "") or "")
    if report_text.strip():
        pages.append({"url": "report", "title": "Research report",
                      "raw_content": report_text})
        sources.append("research_report")
    else:
        for memory in get_research_memories(session_id=session_id, memory_type="research", limit=10):
            text = str(getattr(memory, "content", "") or "")
            if text.strip():
                pages.append({"url": f"memory:{getattr(memory, 'id', '')}",
                              "title": getattr(memory, "title", "") or "Research memory",
                              "raw_content": text})
                sources.append("research_memory")
    materials = [memory for memory in get_working_memories(session_id=session_id)
                 if memory.category == "context"]
    from src.db.database import _decode_evidence_metadata
    archived = None
    for memory in reversed(materials):
        _, archived = _decode_evidence_metadata(getattr(memory, "metadata_json", None))
        if archived is not None:
            break
    if archived is not None:
        from src.agent.research_state import load_archive
        state = load_archive(archived)
        selected_ids = set(state.selected_context_ids)
        for context in state.contexts:
            if context.id not in selected_ids:
                continue
            metadata = context.text.metadata
            pages.append({**metadata, "title": context.text.doc.citation,
                          "url": metadata.get("url") or context.id,
                          "citation": context.text.doc.citation,
                          "raw_content": context.context,
                          "content_kind": "original" if state.schema_version in {2, 3} else "summary"})
            # These are available originals, not a claim of report use/support.
            sources.append("gpt_research_material" if state.schema_version in {2, 3} else "paperqa_evidence")
    for memory in (materials if archived is None else []):
        # Report/outline snapshots are not additional evidence. In particular,
        # historical section snapshots must not contradict the current report.
        if memory.category != "context":
            continue
        text = str(getattr(memory, "content", "") or "")
        if text.strip() and text != report_text:
            pages.append({"url": f"working:{getattr(memory, 'id', '')}",
                          "title": getattr(memory, "title", "") or "Working memory",
                          "raw_content": text})
            sources.append("working_memory")
    try:
        selected = select_context(query, pages,
                                  max_chars=getattr(config, "context_max_chars", 24000),
                                  context_filter=getattr(config, "context_filter", "keyword"))
    except Exception:
        logger.exception("Report context selection failed; using this report")
        selected = report_text
    selected = selected or report_text
    history = [{"role": item.role, "content": item.content}
               for item in get_chat_messages(session_id=session_id, limit=8)
               if item.role in ("user", "assistant") and item.content]
    return {"context_text": selected, "context_used": bool(selected.strip()),
            "sources": list(dict.fromkeys(sources)) if selected.strip() else [],
            "topic": topic, "messages": history}


def _chat_messages(message: str, context_info: dict) -> list[dict[str, str]]:
    # Upstream chat.chat: report context in system, history as role/content
    # messages, and a single latest user turn.
    topic = context_info.get("topic", "")
    system = (f"你是一名研究助手。这次聊天围绕已完成的研究报告进行。"
              f"请基于给定报告和上下文回答，并在回答中引用报告里的来源。"
              f"请用适合聊天阅读的 Markdown 格式。\n当前研究主题：{topic}"
              f"\nReport: {context_info.get('context_text', '')}")
    history = list(context_info.get("messages", []))
    if history and history[-1] == {"role": "user", "content": message}:
        history.pop()  # The synchronous API persists the user turn before calling.
    return [{"role": "system", "content": system}, *history,
            {"role": "user", "content": message}]


def _chat_usage_recorder(config: Configuration, session_id: str):
    def record(usage: dict[str, int]) -> None:
        cost = calc_cost_cny(input_tokens=usage["input_tokens"],
                             output_tokens=usage["output_tokens"],
                             model_id=config.llm_model_id) * 0.14
        update_session_tokens(session_id=session_id,
                              input_tokens=usage["input_tokens"],
                              output_tokens=usage["output_tokens"],
                              cost_usd=round(cost, 6))
    return record


def call_chat_llm(message: str, session_id: str,
                  config: Configuration | None = None) -> dict[str, Any]:
    """Follow-up completion through the same provider/cost boundary as research."""
    from src.agent.llm_gateway import build_gateway
    config = config or Configuration.from_env()
    started = time.monotonic()
    try:
        if not message.strip():
            raise ValueError("message cannot be empty")
        context = get_relevant_context(session_id=session_id, query=message, config=config)
        gateway = build_gateway(config, usage_callback=_chat_usage_recorder(config, session_id))
        answer, _ = gateway.call(_chat_messages(message, context))
        return {"answer": answer, "context_used": context.get("context_used", False),
                "sources": context.get("sources", []),
                "memories_found": len(search_research_memories(query=message, session_id=session_id, limit=10)),
                "topic": context.get("topic", ""),
                "duration_ms": int((time.monotonic() - started) * 1000)}
    except Exception as exc:
        logger.exception("[Chat] Completion failed")
        return {"answer": "", "context_used": False, "sources": [],
                "memories_found": 0, "error": str(exc),
                "duration_ms": int((time.monotonic() - started) * 1000)}


async def call_chat_llm_stream(message: str, session_id: str,
                               config: Configuration | None = None) -> AsyncIterator[dict]:
    """Stream exactly one completion and capture provider usage before done."""
    from src.agent.llm_gateway import build_gateway
    config = config or Configuration.from_env()
    started = time.monotonic()
    try:
        if not message.strip():
            raise ValueError("message cannot be empty")
        # Read history before inserting this user turn to avoid including it twice.
        context = get_relevant_context(session_id=session_id, query=message, config=config)
        create_chat_message(session_id=session_id, role="user", content=message)
        yield {"type": "context_info", "sources": context.get("sources", []),
               "context_chars": len(context.get("context_text", "")),
               "topic": context.get("topic", ""),
               "context_used": context.get("context_used", False)}
        gateway = build_gateway(config, usage_callback=_chat_usage_recorder(config, session_id))
        parts = []
        async with aclosing(gateway.stream(_chat_messages(message, context))) as stream:
            async for token in stream:
                parts.append(token)
                yield {"type": "token", "content": token}
        answer = "".join(parts)
        create_chat_message(session_id=session_id, role="assistant", content=answer)
        yield {"type": "done", "answer": answer, "sources": context.get("sources", []),
               "context_used": context.get("context_used", False), "topic": context.get("topic", ""),
               "duration_ms": int((time.monotonic() - started) * 1000)}
    except Exception as exc:
        logger.exception("[Chat] Streaming completion failed")
        yield {"type": "error", "message": str(exc)}
