"""记忆管理 API - 使用 SQLite 数据库存储 + LLM 生成答案.

基于 Hindsight 设计理念的记忆系统：
- 聊天消息存储到 chat_messages 表
- 研究记忆存储到 research_memories 表
- 使用 LLM 生成真实答案
- 研究完成后自动存储报告
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from src.db.database import (
    create_chat_message,
    get_chat_messages,
    clear_chat_messages,
    create_research_memory,
    get_research_memories,
    search_research_memories,
    clear_research_memories,
    create_session,
    get_report_by_session,
    get_session,
    create_working_memory,
    get_working_memories,
    get_working_memory_by_section,
    update_working_memory,
    clear_working_memories,
    get_or_create_working_memory,
)
from src.db.models_db import SessionDB
from sqlmodel import select

logger = logging.getLogger(__name__)


def get_session_topic(session_id: str) -> str:
    """获取会话的研究主题"""
    with get_session() as session:
        stmt = select(SessionDB).where(SessionDB.id == session_id)
        session_db = session.exec(stmt).first()
        if session_db:
            return session_db.topic or ""
    return ""


# ============================================================================
# API 路由
# ============================================================================


async def chat(request: dict) -> dict[str, Any]:
    """处理聊天消息并使用 LLM 生成答案

    请求体：
    {
        "session_id": "xxx",
        "message": "用户消息",
        "include_history": true,
        "include_memories": true
    }
    """
    session_id = request.get("session_id")
    message = request.get("message", "")

    if not isinstance(session_id, str) or not session_id.strip() or not isinstance(message, str) or not message.strip():
        raise HTTPException(status_code=400, detail="session_id 和 message 不能为空")
    session_id, message = session_id.strip(), message.strip()

    # 获取会话主题
    topic = get_session_topic(session_id)

    # 确保会话存在
    try:
        if not topic:
            create_session(session_id=session_id, topic="聊天会话")
    except Exception:
        pass  # 会话已存在

    # 存储用户消息到数据库
    create_chat_message(
        session_id=session_id,
        role="user",
        content=message,
        message_type="chat",
    )

    # 存储用户问题到研究记忆
    question_memory_id = f"q-{uuid.uuid4().hex[:12]}"
    create_research_memory(
        memory_id=question_memory_id,
        session_id=session_id,
        memory_type="question",
        content=message,
        title="用户问题",
        tags=["question", "chat"] + ([topic[:20]] if topic else []),
        metadata={"source": "chat", "topic": topic},
    )

    # 调用 LLM 生成答案
    try:
        from src.agent.chat_llm import call_chat_llm
        llm_result = await run_in_threadpool(
            call_chat_llm,
            message=message,
            session_id=session_id,
        )
        if llm_result.get("error"):
            raise HTTPException(status_code=502, detail=str(llm_result["error"]))
        response_text = llm_result.get("answer", "")
        if not isinstance(response_text, str) or not response_text.strip():
            raise HTTPException(status_code=502, detail="模型未返回有效回答")
        context_used = llm_result.get("context_used", False)
        sources = llm_result.get("sources", [])
        memories_found = llm_result.get("memories_found", 0)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"LLM 调用失败: {e}")
        raise HTTPException(status_code=502, detail="聊天模型调用失败") from e

    # 存储助手消息到数据库
    create_chat_message(
        session_id=session_id,
        role="assistant",
        content=response_text,
        message_type="chat",
    )

    # 存储助手回答到研究记忆
    answer_memory_id = f"a-{uuid.uuid4().hex[:12]}"
    create_research_memory(
        memory_id=answer_memory_id,
        session_id=session_id,
        memory_type="answer",
        content=response_text,
        title="AI 回答",
        tags=["answer", "chat"] + ([topic[:20]] if topic else []),
        metadata={
            "question_id": question_memory_id,
            "source": "chat",
            "topic": topic,
            "context_used": context_used,
            "sources": sources,
        },
    )

    logger.info(
        f"[Chat] session={session_id[:8]}, "
        f"context_used={context_used}, sources={sources}, memories={memories_found}"
    )

    return {
        "session_id": session_id,
        "message": response_text,
        "memory_id": question_memory_id,
        "answer_id": answer_memory_id,
        "context_used": context_used,
        "sources": sources,
        "memories_found": memories_found,
        "topic": topic,
    }


async def get_history(session_id: str, limit: int = 100) -> dict[str, Any]:
    """获取对话历史（从数据库）"""
    messages = get_chat_messages(session_id, limit=limit)

    return {
        "session_id": session_id,
        "messages": [
            {
                "id": msg.id,
                "role": msg.role,
                "content": msg.content,
                "created_at": str(msg.created_at) if msg.created_at else None,
            }
            for msg in messages
        ],
        "total": len(messages),
    }


async def clear_history(session_id: str) -> dict[str, Any]:
    """清空对话历史（从数据库删除）"""
    count = clear_chat_messages(session_id)
    return {
        "session_id": session_id,
        "deleted_count": count,
    }


async def recall_memories(request: dict) -> dict[str, Any]:
    """检索相关记忆"""
    session_id = request.get("session_id")
    query = request.get("query", "")

    if not query:
        raise HTTPException(status_code=400, detail="query 不能为空")

    # 搜索研究记忆
    memories = search_research_memories(
        query=query,
        session_id=session_id,
        limit=10,
    )

    return {
        "memories": [
            {
                "id": m.id,
                "memory_id": m.memory_id,
                "type": m.memory_type,
                "title": m.title,
                "content": m.content[:300],
                "summary": m.summary,
                "relevance_score": m.relevance_score,
                "created_at": str(m.created_at) if m.created_at else None,
            }
            for m in memories
        ],
        "total": len(memories),
    }


async def get_memories(session_id: str, memory_type: str | None = None, memory_category: str | None = None) -> dict[str, Any]:
    """获取会话的所有研究记忆

    Args:
        session_id: 会话 ID
        memory_type: 可选，按类型过滤（research/insight/question/answer/feedback）
        memory_category: 可选，按分类过滤（working/episodic/semantic）
    """
    memories = get_research_memories(session_id, memory_type=memory_type)

    # 按 memory_category 过滤
    if memory_category:
        memories = [m for m in memories if m.memory_category == memory_category]

    return {
        "session_id": session_id,
        "memories": [
            {
                "id": m.id,
                "memory_id": m.memory_id,
                "type": m.memory_type,
                "category": m.memory_category,
                "title": m.title,
                "content": m.content[:300],
                "summary": m.summary,
                "relevance_score": m.relevance_score,
                "created_at": str(m.created_at) if m.created_at else None,
            }
            for m in memories
        ],
        "total": len(memories),
    }


# =============================================================================
# 工作记忆 API - Stage 8.2
# =============================================================================


async def get_working(request: dict) -> dict[str, Any]:
    """获取会话的工作记忆

    请求体：
    {
        "session_id": "xxx",
        "category": "section"  // 可选
    }
    """
    session_id = request.get("session_id")
    category = request.get("category")

    if not session_id:
        raise HTTPException(status_code=400, detail="session_id 不能为空")

    memories = get_working_memories(session_id, category=category)

    return {
        "session_id": session_id,
        "memories": [
            {
                "id": m.id,
                "memory_id": m.memory_id,
                "category": m.category,
                "section_id": m.section_id,
                "title": m.title,
                "content": m.content,
                "summary": m.summary,
                "created_at": str(m.created_at) if m.created_at else None,
            }
            for m in memories
        ],
        "total": len(memories),
    }


async def update_working(request: dict) -> dict[str, Any]:
    """更新工作记忆内容

    请求体：
    {
        "memory_id": "xxx",
        "content": "新内容",
        "title": "新标题"
    }
    """
    memory_id = request.get("memory_id")
    content = request.get("content")
    title = request.get("title")

    if not memory_id:
        raise HTTPException(status_code=400, detail="memory_id 不能为空")

    memory = update_working_memory(
        memory_id=memory_id,
        content=content,
        title=title,
    )

    if not memory:
        raise HTTPException(status_code=404, detail="工作记忆不存在")

    return {
        "memory_id": memory.memory_id,
        "category": memory.category,
        "title": memory.title,
        "updated": True,
    }


async def clear_working(session_id: str) -> dict[str, Any]:
    """清空会话的工作记忆"""
    count = clear_working_memories(session_id)
    return {
        "session_id": session_id,
        "deleted_count": count,
    }


async def store_research(request: dict) -> dict[str, Any]:
    """存储研究会话到记忆"""
    session_id = request.get("session_id", "default")
    topic = request.get("topic", "")
    outline = request.get("outline", "")
    content = request.get("content", "")

    # 确保会话存在
    try:
        create_session(session_id=session_id, topic=topic)
    except Exception:
        pass

    # 存储研究报告
    memory_id = f"research-{uuid.uuid4().hex[:12]}"
    summary = content[:200] + "..." if len(content) > 200 else content

    create_research_memory(
        memory_id=memory_id,
        session_id=session_id,
        memory_type="research",
        content=content,
        title=f"研究：{topic}",
        summary=summary,
        metadata={"outline": outline, "source": "research_completed"},
        tags=["research", topic[:20] if topic else "unknown"],
    )

    return {
        "memory_id": memory_id,
        "session_id": session_id,
        "topic": topic,
        "stored": True,
    }


async def get_research_summary(session_id: str) -> dict[str, Any]:
    """获取研究会话摘要"""
    # 获取研究报告
    report = get_report_by_session(session_id)

    # 获取研究记忆
    memories = get_research_memories(session_id, memory_type="research")

    summary_parts = []

    if report and report.content:
        summary_parts.append(f"研究报告：\n{report.content[:500]}...")

    for m in memories[-3:]:  # 最近3条
        if m.title:
            summary_parts.append(f"【{m.title}】\n{m.summary}")

    return {
        "session_id": session_id,
        "summary": "\n\n".join(summary_parts) if summary_parts else "暂无研究摘要",
    }


async def clear_memories(session_id: str) -> dict[str, Any]:
    """清空会话的所有记忆"""
    count = clear_research_memories(session_id)
    return {
        "session_id": session_id,
        "deleted_count": count,
    }
