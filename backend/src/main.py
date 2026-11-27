"""FastAPI entrypoint for BI_Agent research assistant."""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime
from contextlib import aclosing, asynccontextmanager
import threading
import uuid
from typing import Any, AsyncIterator, Dict, Iterator, Optional
from urllib.parse import quote

# 添加 backend 目录到 Python 路径（供 uvicorn 和直接运行使用）
_backend_dir = os.path.dirname(os.path.abspath(__file__))  # backend/src
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

# PyCharm 用户：请将 backend/ 目录标记为 Sources Root
# 这样 src.agent, src.db 等导入就能被正确识别
from src.agent.requests import ResearchRequest, CreateSessionRequest, build_config as _build_config
from src.agent.research import BIResearchAgent, get_user_friendly_error
from src.db.database import init_db
from src.api.research_stream import ResearchRunRegistry, SessionConflict


# Importing the ASGI application must not load credentials, open the production
# database, or configure process-wide log handlers. Startup owns those effects.
logger = logging.getLogger(__name__)
_log_dir = os.path.join(os.path.dirname(_backend_dir), "logs")


def _initialize_runtime() -> None:
    env_path = os.path.join(os.path.dirname(_backend_dir), ".env")
    if os.path.exists(env_path):
        from dotenv import load_dotenv
        load_dotenv(env_path, override=True)
    os.makedirs(_log_dir, exist_ok=True)
    if not any(getattr(handler, "_bi_agent", False) for handler in logger.handlers):
        handler = logging.FileHandler(
            os.path.join(_log_dir, f"bi_agent_{datetime.now():%Y-%m-%d}.log"),
            encoding="utf-8",
        )
        handler._bi_agent = True
        handler.setFormatter(logging.Formatter(
            "%(asctime)s | %(levelname)-5s | %(name)s:%(funcName)s - %(message)s"
        ))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        for namespace in ("src.agent", "src.services"):
            business_logger = logging.getLogger(namespace)
            business_logger.setLevel(logging.INFO)
            business_logger.addHandler(handler)
    init_db()
    # Compatibility migration for databases created before token tracking.
    from src.db.database import engine
    with engine.begin() as conn:
        columns = {row[1] for row in conn.execute(text("PRAGMA table_info(sessions)"))}
        for name, definition in (
            ("token_input", "INTEGER DEFAULT 0"),
            ("token_output", "INTEGER DEFAULT 0"),
            ("token_cost_usd", "REAL DEFAULT 0.0"),
        ):
            if name not in columns:
                conn.execute(text(f"ALTER TABLE sessions ADD COLUMN {name} {definition}"))


class ResearchResponse(BaseModel):
    """研究响应"""
    report_markdown: str = Field(..., description="Markdown格式的研究报告")
    todo_items: list[dict[str, Any]] = Field(default_factory=list, description="TODO列表")
    outline: Optional[dict[str, Any]] = Field(default=None, description="大纲")


def create_app(*, initialize: bool = True) -> FastAPI:
    """Create the ASGI app; external resources initialize only at startup."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if initialize:
            _initialize_runtime()
        yield

    app = FastAPI(title="BI_Agent - 科研综述智能助手", lifespan=lifespan)
    runs = ResearchRunRegistry()
    session_lock = threading.RLock()
    app.state.research_runs = runs

    def assert_session_input(session: Any, topic: str, scope: str) -> None:
        if (session.topic, session.search_scope) != (topic, scope):
            raise HTTPException(status_code=409, detail="该会话已绑定其他主题或检索范围，请创建新会话")

    def require_session(session_id: str) -> Any:
        from src.db.database import get_session_by_id
        session = get_session_by_id(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
        return session

    # CORS 配置
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/healthz")
    def health_check() -> Dict[str, str]:
        """健康检查"""
        return {"status": "ok"}

    @app.post("/research", response_model=ResearchResponse)
    def run_research(payload: ResearchRequest) -> ResearchResponse:
        """执行研究（非流式）"""
        try:
            config = _build_config(payload)
            agent = BIResearchAgent(config=config, **({"source_urls": payload.source_urls} if payload.source_urls else {}))
            result = agent.run(payload.topic, **({"custom_prompt": payload.custom_prompt} if payload.custom_prompt else {}))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Research failed")
            raise HTTPException(status_code=500, detail="研究失败") from exc

        # 序列化 TODO 项
        todo_payload = [
            {
                "id": item.id,
                "title": item.title,
                "intent": item.intent,
                "query": item.query,
                "status": item.status,
                "summary": item.summary,
            }
            for item in result.todo_items
        ]

        # 序列化大纲
        outline_payload = None
        if result.outline:
            outline_payload = {
                "title": result.outline.title,
                "sections": [
                    {
                        "id": s.id,
                        "title": s.title,
                        "description": s.description,
                        "order": s.order,
                        "status": s.status,
                    }
                    for s in result.outline.sections
                ]
            }

        return ResearchResponse(
            report_markdown=result.report_markdown or result.running_summary or "",
            todo_items=todo_payload,
            outline=outline_payload,
        )

    # =============================================================================
    # 会话预创建接口（避免前端跳转时序问题）
    # =============================================================================

    @app.post("/api/research/session")
    def create_research_session(payload: CreateSessionRequest) -> dict[str, Any]:
        """预创建研究会话（在前端跳转前调用）"""
        from src.db.database import create_session, get_session_by_id
        from src.agent.source_inputs import bind_source_urls
        from src.agent.research_runtime import bind_writing_task
        with session_lock:
            existing = get_session_by_id(payload.session_id)
            if existing:
                assert_session_input(existing, payload.topic, payload.search_scope)
                try:
                    sources = bind_source_urls(payload.session_id, payload.source_urls,
                                              allow_new=existing.status == "created")
                    bind_writing_task(payload.session_id, payload.custom_prompt,
                                      allow_new=existing.status == "created")
                except ValueError as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc
                return {"session_id": payload.session_id, "status": existing.status, "source_urls": sources}
            session = create_session(
                session_id=payload.session_id, topic=payload.topic,
                search_scope=payload.search_scope,
            )
            sources = bind_source_urls(payload.session_id, payload.source_urls, allow_new=True)
            bind_writing_task(payload.session_id, payload.custom_prompt, allow_new=True)
            return {"session_id": payload.session_id, "status": session.status, "source_urls": sources}

    # =============================================================================
    # Stream subscribers share one session-owned producer. Reconnects replay events.
    # =============================================================================

    @app.get("/api/research/stream")
    def stream_research(
        request: Request, topic: str | None = None, search_scope: str | None = None,
        session_id: str | None = None, custom_prompt: str | None = None,
        source_urls: list[str] | None = Query(default=None),
    ) -> StreamingResponse:
        from src.db.database import (
            create_session, get_session_by_id, get_report_by_session, update_session_status,
        )
        try:
            # The UI saves the complete JSON request before subscribing. Reuse
            # that input instead of encoding a long topic/source list in a GET
            # URL. Explicit legacy query parameters still undergo identity checks.
            if topic is None:
                if session_id is None:
                    raise ValueError("缺少研究主题或已有会话 ID")
                session_id = CreateSessionRequest(topic="lookup", session_id=session_id).session_id
                from src.agent.source_inputs import get_source_urls
                from src.db.database import get_working_memories
                with session_lock:
                    saved = get_session_by_id(session_id)
                    if saved is None:
                        raise HTTPException(status_code=404, detail="Session not found")
                    topic = saved.topic
                    if search_scope is None:
                        search_scope = saved.search_scope
                    if source_urls is None:
                        source_urls = get_source_urls(session_id)
                    if custom_prompt is None:
                        tasks = get_working_memories(session_id, category="writing_task")
                        if len(tasks) > 1:
                            raise ValueError("会话写作要求记录不唯一，请检查会话")
                        custom_prompt = tasks[0].content if tasks else ""
            payload = ResearchRequest(topic=topic, search_scope=search_scope if search_scope is not None else "all", custom_prompt=custom_prompt or "",
                                      source_urls=source_urls or [])
            effective_id = str(uuid.uuid4()) if session_id is None else CreateSessionRequest(
                topic=payload.topic, search_scope=payload.search_scope, session_id=session_id,
            ).session_id
            raw_cursor = request.headers.get("last-event-id", "0")
            after_id = int(raw_cursor)
            if after_id < 0:
                raise ValueError("Last-Event-ID 必须为非负整数")
            config = _build_config(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with session_lock:
            existing = get_session_by_id(effective_id)
            if existing:
                assert_session_input(existing, payload.topic, payload.search_scope)
                if existing.status != "created":
                    from src.agent.research_runtime import assert_writing_task
                    try:
                        assert_writing_task(effective_id, payload.custom_prompt)
                    except ValueError as exc:
                        raise HTTPException(status_code=409, detail=str(exc)) from exc
            else:
                existing = create_session(effective_id, payload.topic, payload.search_scope)

            from src.agent.source_inputs import bind_source_urls
            try:
                bind_source_urls(effective_id, payload.source_urls, allow_new=existing.status == "created")
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

            owned = runs.get(effective_id)
            if owned is not None:
                # Validate the in-memory owner as well as the persisted request.
                if (owned.topic, owned.search_scope, owned.custom_prompt) != (payload.topic, payload.search_scope, payload.custom_prompt):
                    raise HTTPException(status_code=409, detail="会话输入与当前研究不一致")
                run = owned
            else:
                def producer() -> Iterator[dict[str, Any]]:
                    try:
                        agent = BIResearchAgent(config=config, session_id=effective_id,
                            **({"source_urls": payload.source_urls} if payload.source_urls else {}))
                        yield from agent.run_stream(payload.topic, **({"custom_prompt": payload.custom_prompt} if payload.custom_prompt else {}))
                    except Exception as exc:
                        logger.exception("Streaming research failed")
                        update_session_status(effective_id, "failed", error_message=str(exc))
                        yield {"type": "error", "message": get_user_friendly_error(exc)}

                if existing.status == "completed":
                    report = get_report_by_session(effective_id)
                    if not report or not report.content:
                        raise HTTPException(status_code=409, detail="会话已完成但报告缺失，请检查会话记录")
                    # An application restart can restore the final result from DB.
                    # Event IDs restart with this snapshot, so replay it in full.
                    after_id = 0
                    # Restore the same delivery metadata as ResearchRuntime's
                    # completed branch. A completed execution can still contain
                    # a partial/insufficient report; do not erase that distinction.
                    stored_events = []
                    if report.outline is not None:
                        stored_events.append({"type": "outline", "data": report.outline})
                    from src.db.database import get_evidence_state
                    snapshot = get_evidence_state(effective_id)
                    if snapshot is not None:
                        from src.agent.research_state import load_archive
                        from src.agent.report_structure import report_outcome
                        state = load_archive(snapshot)
                        stored_events.append({"type": "report_outcome",
                            "status": report_outcome(state.section_runs, report=report.content,
                                                     has_context=bool(state.selected_context_ids)),
                            "sections": [{"id": row["section_id"], "status": row["status"],
                                          "error": row["error"]} for row in state.section_runs]})
                    stored_events.append({"type": "final_report", "report": report.content})
                    from src.agent.gpt_review.runtime import load_archive as load_review, summary_event
                    review_archive = load_review(effective_id)
                    if review_archive is not None:
                        stored_events.append(summary_event(review_archive))
                    stored_events.append({"type": "done"})
                    producer = lambda: iter(stored_events)
                elif existing.status in {"failed", "cancelled"}:
                    after_id = 0
                    message = existing.error_message or "研究已失败或取消，请创建新会话重试"
                    producer = lambda: iter([{"type": "error", "message": message}])
                elif existing.status == "running":
                    # No owner means another worker or a process restart. Never
                    # silently launch a second paid research task for this ID.
                    raise HTTPException(status_code=409, detail="该会话正在其他进程运行或运行已中断，请查看会话状态")
                run = runs.get_or_start(
                    effective_id, payload.topic, payload.search_scope, producer,
                    custom_prompt=payload.custom_prompt,
                )

        if after_id > len(run.events):
            after_id = 0

        return StreamingResponse(
            run.iter_sse(after_id), media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache", "Connection": "keep-alive",
                "X-Accel-Buffering": "no", "X-Session-ID": effective_id,
            },
        )

    # =============================================================================
    # 会话管理接口
    # =============================================================================

    @app.get("/sessions")
    def list_sessions() -> list[dict[str, Any]]:
        """列出所有会话（带记忆统计）"""
        from src.db.database import list_sessions_with_stats as db_list_sessions
        return db_list_sessions()

    @app.get("/sessions/{session_id}")
    def get_session(session_id: str) -> dict[str, Any]:
        """获取指定会话详情"""
        from src.db.database import get_session_detail, get_evidence_state, stored_report_outcome
        from src.agent.source_inputs import get_source_urls
        session = get_session_detail(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        # Available-source registry; this is not a list of proven support.
        evidence = get_evidence_state(session_id)
        from src.agent.gpt_review.runtime import load_archive as load_review, summary as review_summary
        return {**session, "source_urls": get_source_urls(session_id),
                "review": review_summary(load_review(session_id)),
                "reference_registry": evidence["reference_registry"] if evidence is not None else None,
                "citation_observation": evidence.get("citation_observation") if evidence is not None else None,
                "report_outcome": stored_report_outcome(
                    session["report"].content if session["report"] else None, evidence)}

    @app.get("/api/research/report/{session_id}/download")
    def download_research_report(session_id: str) -> Response:
        """Deliver saved Markdown over HTTP, like GPT's report file links.

        The BI database is the canonical saved report. Do not regenerate it,
        accept client draft text, or impose a content/quality acceptance gate.
        """
        from src.db.database import get_report_by_session
        require_session(session_id)
        report = get_report_by_session(session_id)
        if report is None or report.content is None:
            raise HTTPException(status_code=404, detail="已保存的研究报告不存在")
        filename = quote(f"research-report-{session_id}.md", safe="")
        return Response(
            content=report.content.encode("utf-8"), media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=\"research-report.md\"; filename*=UTF-8''{filename}",
                     "Cache-Control": "no-store"},
        )

    @app.delete("/sessions/{session_id}")
    def delete_session(session_id: str) -> dict[str, Any]:
        """删除会话及其所有关联数据"""
        from src.db.database import delete_session as db_delete_session
        with session_lock:
            session = require_session(session_id)
            if session.status == "running":
                raise HTTPException(status_code=409, detail="研究仍在进行，请完成后再删除会话")
            try:
                runs.discard(session_id)
            except SessionConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            db_delete_session(session_id)
        return {"deleted": session_id, "success": True}

    # =============================================================================
    # 章节修正接口（后续可扩展为人机协作）
    # =============================================================================

    @app.post("/api/section/revise")
    def revise_section(payload: dict) -> dict:
        """修正指定章节内容"""
        section_title = payload.get("section_title", "")
        user_feedback = payload.get("user_feedback", "")
        original_content = payload.get("original_content", "")

        if not user_feedback:
            raise HTTPException(status_code=400, detail="缺少用户修正指令")

        session_id = payload.get("session_id", "")
        if session_id:
            require_session(session_id)
        try:
            agent = BIResearchAgent(session_id=session_id or None)
            revised = agent.revise_section(
                section_title=section_title,
                user_feedback=user_feedback,
                original_content=original_content,
            )
            return {"revised_content": revised}
        except Exception as exc:
            logger.exception("章节修正失败")
            raise HTTPException(status_code=500, detail=str(exc))

    # =============================================================================
    # 章节精细修改接口（Iteration 8.2 - 基于 HyDE 思想）
    # =============================================================================

    @app.post("/api/section/title-candidates")
    def section_title_candidates(payload: dict) -> dict:
        """
        情况1-分支A：生成多个候选标题

        请求体：
        {
            "section_description": "章节描述或内容摘要",
            "original_title": "原标题（可选）"
        }
        """
        section_description = payload.get("section_description", "")
        original_title = payload.get("original_title", "")

        if not section_description:
            raise HTTPException(status_code=400, detail="缺少章节描述")

        session_id = payload.get("session_id", "")
        if session_id:
            require_session(session_id)
        try:
            agent = BIResearchAgent(session_id=session_id or None)
            candidates = agent.generate_title_candidates(
                section_description=section_description,
                original_title=original_title,
            )
            return {"candidates": candidates}
        except Exception as exc:
            logger.exception("生成候选标题失败")
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/section/title-revise")
    def section_title_revise(payload: dict) -> dict:
        """
        情况1-分支B：只换标题，内容不变

        请求体：
        {
            "new_title": "新标题",
            "original_title": "原标题",
            "original_content": "原章节内容"
        }
        """
        new_title = payload.get("new_title", "")
        original_title = payload.get("original_title", "")
        original_content = payload.get("original_content", "")

        if not new_title or not original_content:
            raise HTTPException(status_code=400, detail="缺少新标题或原内容")

        session_id = payload.get("session_id", "")
        if session_id:
            require_session(session_id)
        try:
            agent = BIResearchAgent(session_id=session_id or None)
            revised = agent.revise_title_only(
                new_title=new_title,
                original_title=original_title,
                original_content=original_content,
            )
            return {"revised_content": revised}
        except Exception as exc:
            logger.exception("标题修改失败")
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/section/paragraph-replace")
    def section_paragraph_replace(payload: dict) -> dict:
        """
        情况2-操作A：段落替换（HyDE 融合策略）

        流程：用户提问 -> LLM 生成假设性答案 -> 答案融合原文 -> 新段落

        请求体：
        {
            "user_question": "用户提问",
            "original_paragraph": "原段落内容",
            "report_language": "zh",   # 报告语言（zh/en）
            "conversation_history": [],  # 会话历史 [{role, content}, ...]
            "session_id": "会话ID（可选）"
        }
        """
        user_question = payload.get("user_question", "")
        original_paragraph = payload.get("original_paragraph", "")
        session_id = payload.get("session_id", "")
        report_language = payload.get("report_language", "en")
        conversation_history = payload.get("conversation_history", [])

        if not user_question or not original_paragraph:
            raise HTTPException(status_code=400, detail="缺少用户提问或原段落")
        if session_id:
            require_session(session_id)

        try:
            logger.info(f"[HyDE-replace] session={session_id} | q_len={len(user_question)} | para_len={len(original_paragraph)}")
            agent = BIResearchAgent(session_id=session_id or None)
            revised = agent.revise_paragraph_replace(
                user_question=user_question,
                original_paragraph=original_paragraph,
                session_id=session_id,
                report_language=report_language,
                conversation_history=conversation_history,
            )
            logger.info(f"[HyDE-replace] OK | revised_len={len(revised)}")
            return {"revised_content": revised}
        except Exception as exc:
            logger.exception("段落替换失败")
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/section/paragraph-fusion")
    def section_paragraph_fusion(payload: dict) -> dict:
        """
        情况2-操作B：内容融合（HyDE 生成策略）

        流程：用户提问 -> LLM 生成假设性答案 -> 理解意图 -> 重新生成段落

        与 replace 的区别：replace 保留原文结构，fusion 完全重新生成

        请求体：
        {
            "user_question": "用户提问",
            "original_paragraph": "原段落内容",
            "report_language": "zh",
            "conversation_history": [],
            "session_id": "会话ID（可选）"
        }
        """
        user_question = payload.get("user_question", "")
        original_paragraph = payload.get("original_paragraph", "")
        session_id = payload.get("session_id", "")
        report_language = payload.get("report_language", "en")
        conversation_history = payload.get("conversation_history", [])

        if not user_question or not original_paragraph:
            raise HTTPException(status_code=400, detail="缺少用户提问或原段落")
        if session_id:
            require_session(session_id)

        try:
            logger.info(f"[HyDE-fusion] session={session_id} | q_len={len(user_question)} | para_len={len(original_paragraph)}")
            agent = BIResearchAgent(session_id=session_id or None)
            revised = agent.revise_paragraph_fusion(
                user_question=user_question,
                original_paragraph=original_paragraph,
                session_id=session_id,
                report_language=report_language,
                conversation_history=conversation_history,
            )
            logger.info(f"[HyDE-fusion] OK | revised_len={len(revised)}")
            return {"revised_content": revised}
        except Exception as exc:
            logger.exception("内容融合失败")
            raise HTTPException(status_code=500, detail=str(exc))

    # ============================================================
    # 统一修订接口（Intent-driven UX 重构 v4.0）
    # 前端只需发一个 user_instruction，大模型自动识别意图并处理
    # ============================================================
    @app.post("/api/section/revise-unified")
    def section_revise_unified(payload: dict) -> dict:
        """
        统一修订接口：用户只需输入自然语言指令，大模型自适应处理替换/扩写/风格调整。

        请求体：
        {
            "user_instruction": "用户的修改指令（自然语言，如'语气更学术'、'补充数据'、'缩写这段'）",
            "target_paragraph": "原始段落内容",
            "context_before": "前文上下文（可选）",
            "session_id": "会话ID（可选）"
        }

        返回：
        {
            "revised_content": "修订后的完整段落"
        }
        """
        user_instruction = payload.get("user_instruction", "")
        target_paragraph = payload.get("target_paragraph", "")
        context_before = payload.get("context_before", "")
        session_id = payload.get("session_id", "")

        if not user_instruction or not target_paragraph:
            raise HTTPException(status_code=400, detail="缺少修改指令或原段落")
        if session_id:
            require_session(session_id)

        try:
            logger.info(f"[revise-unified] session={session_id} | inst={user_instruction[:60]} | para_len={len(target_paragraph)}")
            agent = BIResearchAgent(session_id=session_id or None)
            revised = agent.revise_paragraph_unified(
                user_instruction=user_instruction,
                target_paragraph=target_paragraph,
                context_before=context_before,
                session_id=session_id,
            )
            logger.info(f"[revise-unified] OK | revised_len={len(revised)}")
            return {"revised_content": revised}
        except Exception as exc:
            logger.exception("统一修订失败")
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/report/update")
    def update_report_content(payload: dict) -> dict:
        """
        更新报告内容和章节索引（持久化）。

        用于：用户每次确认修订后，把前端最新 reportContent 写回数据库，
        同时自动重建章节索引。

        请求体：
        {
            "session_id": "会话ID",
            "content": "最新的报告 markdown 内容"
        }
        """
        session_id = payload.get("session_id", "")
        content = payload.get("content", "")

        if not session_id or not content:
            raise HTTPException(status_code=400, detail="缺少 session_id 或 content")

        try:
            from src.db.database import update_report, get_evidence_state, stored_report_outcome
            with session_lock:
                session = require_session(session_id)
                run = runs.get(session_id)
                if session.status == "running" or (run and not run.finished):
                    raise HTTPException(status_code=409, detail="研究仍在进行，请完成后再修改报告")
                report = update_report(session_id, content)
                if not report:
                    raise HTTPException(status_code=404, detail="会话不存在或报告未生成")
                # The persisted revision is now the canonical final result.
                runs.discard(session_id)
                evidence = get_evidence_state(session_id)
            return {
                "status": "ok",
                "session_id": session_id,
                "report_id": report.id,
                "content": report.content,
                "outline": report.outline,
                "content_len": len(report.content),
                "citation_observation": (evidence or {}).get("citation_observation"),
                "report_outcome": stored_report_outcome(report.content, evidence),
                "section_count": len(report.section_index) if report.section_index else 0,
            }
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("更新报告失败")
            if isinstance(exc, ValueError):
                raise HTTPException(status_code=400, detail=str(exc))
            raise HTTPException(status_code=500, detail=str(exc))

    @app.post("/api/section/locate")
    def locate_section(payload: dict) -> dict:
        """
        在数据库中根据 session_id + target 文本定位报告行。

        定位策略：先精确匹配；失败则按换行拆分 target，逐行模糊匹配。
        这样无论用户选中了单行还是多行（含意外换行符），总有一行能对上。

        请求体：
        {
            "session_id": "会话ID",
            "target": "用户选中的原文"
        }
        返回：
        {
            "found": true,
            "line_index": 88,
            "line_text": "本综述严格遵循..."
        }
        或
        {
            "found": false
        }
        """
        session_id = payload.get("session_id", "")
        target = payload.get("target", "")

        if not session_id or not target:
            raise HTTPException(status_code=400, detail="缺少 session_id 或 target")

        try:
            from src.db.database import get_report_by_session
            report = get_report_by_session(session_id)
            # 诊断日志：同时写入后端终端 stdout（供调试）和日志文件
            diag_msg = f"[LOCATE] session={session_id[:20]} | target_len={len(target)} | target={target[:100]!r}"
            logger.info(diag_msg)
            print(diag_msg, flush=True)  # 强制刷新 stdout，实时输出到终端
            if not report or not report.content:
                logger.warning(f"[LOCATE] no report found for session={session_id}")
                print(f"[LOCATE] no report found", flush=True)
                return {"found": False}

            report_lines = report.content.split('\n')
            print(f"[LOCATE] DB content len={len(report.content)}, lines={len(report_lines)}, target_in_db={target in report.content}", flush=True)

            # 策略1：精确匹配（向后兼容单行选中场景）
            for i, line in enumerate(report_lines):
                if target in line:
                    logger.info(f"[LOCATE] FOUND(exact) at line={i} | line_len={len(line)} | line={line[:80]}")
                    return {
                        "found": True,
                        "line_index": i,
                        "line_text": line,
                    }

            # 策略2：拆分 target，逐行匹配（处理多行选中含换行符的场景）
            target_lines = target.split('\n')
            for target_line in target_lines:
                clean_line = target_line.strip()
                # 跳过太短的行，避免匹配标点或页眉页脚等碎片
                if len(clean_line) < 10:
                    continue
                for i, report_line in enumerate(report_lines):
                    if clean_line in report_line:
                        logger.info(f"[LOCATE] FOUND(fuzzy) at line={i} | matched_line={clean_line[:80]}")
                        return {
                            "found": True,
                            "line_index": i,
                            "line_text": report_line,
                        }

            logger.warning(f"[LOCATE] NOT_FOUND | scanned={len(report_lines)} lines | target={target[:80]}")
            return {"found": False}
        except Exception as exc:
            logger.exception("定位失败")
            raise HTTPException(status_code=500, detail=str(exc))

    # =============================================================================
    # 记忆系统 API（Stage 8）
    # =============================================================================

    @app.get("/memory/health")
    def memory_health() -> dict[str, Any]:
        """记忆系统健康检查"""
        return {
            "status": "ok",
            "memory_types": ["chat_messages", "research_memories"],
        }

    @app.get("/memory/history/{session_id}")
    async def get_memory_history(session_id: str, limit: int = 100) -> dict[str, Any]:
        """获取对话历史（从数据库）"""
        from src.api.memory_api import get_history
        return await get_history(session_id, limit)

    @app.post("/memory/chat")
    async def memory_chat(request: dict) -> dict[str, Any]:
        """记忆对话接口（存储到数据库）"""
        from src.api.memory_api import chat
        return await chat(request)

    @app.post("/memory/recall")
    async def memory_recall(request: dict) -> dict[str, Any]:
        """记忆检索接口"""
        from src.api.memory_api import recall_memories
        return await recall_memories(request)

    @app.delete("/memory/history/{session_id}")
    async def clear_memory_history(session_id: str) -> dict[str, Any]:
        """清空会话记忆（从数据库删除）"""
        from src.api.memory_api import clear_history
        return await clear_history(session_id)

    @app.get("/memory/memories/{session_id}")
    async def get_session_memories(
        session_id: str,
        memory_type: str | None = None,
        memory_category: str | None = None,
    ) -> dict[str, Any]:
        """获取会话的所有研究记忆（支持按 memory_category 过滤）"""
        from src.api.memory_api import get_memories
        return await get_memories(session_id, memory_type, memory_category)

    @app.post("/memory/research/store")
    async def store_research_memory(request: dict) -> dict[str, Any]:
        """存储研究会话到记忆"""
        from src.api.memory_api import store_research
        return await store_research(request)

    @app.get("/memory/research/summary/{session_id}")
    async def get_research_summary(session_id: str) -> dict[str, Any]:
        """获取研究会话摘要"""
        from src.api.memory_api import get_research_summary
        return await get_research_summary(session_id)

    @app.delete("/memory/memories/{session_id}")
    async def clear_session_memories(session_id: str) -> dict[str, Any]:
        """清空会话的所有记忆"""
        from src.api.memory_api import clear_memories
        return await clear_memories(session_id)

    # 工作记忆 API - Stage 8.2
    @app.post("/memory/working/get")
    async def get_working_memory(request: dict) -> dict[str, Any]:
        """获取会话的工作记忆"""
        from src.api.memory_api import get_working
        return await get_working(request)

    @app.post("/memory/working/update")
    async def update_working_memory(request: dict) -> dict[str, Any]:
        """更新工作记忆内容"""
        from src.api.memory_api import update_working
        return await update_working(request)

    @app.delete("/memory/working/{session_id}")
    async def clear_working_memory(session_id: str) -> dict[str, Any]:
        """清空会话的工作记忆"""
        from src.api.memory_api import clear_working
        return await clear_working(session_id)

    # =============================================================================
    # 流式继续会话 API - Iteration 8.3
    # =============================================================================
    @app.get("/memory/chat/stream")
    async def stream_chat(
        session_id: str,
        message: str,
    ) -> StreamingResponse:
        """流式继续会话（SSE）

        参数：
        - session_id: 会话 ID
        - message: 用户消息
        """
        import logging as _logging
        _logger = _logging.getLogger(__name__)

        if not session_id or not message:
            raise HTTPException(status_code=400, detail="session_id 和 message 不能为空")
        require_session(session_id)

        async def event_iterator() -> AsyncIterator[bytes]:
            """异步生成器：解除 SSE 缓冲，实现逐字流式输出."""
            import logging as _logging
            _logger = _logging.getLogger(__name__)
            try:
                from src.agent.chat_llm import call_chat_llm_stream
                async with aclosing(call_chat_llm_stream(
                    message=message,
                    session_id=session_id,
                )) as stream:
                    async for event in stream:
                        # 每次 yield 之间有 await 点 → FastAPI 立即 flush SSE buffer
                        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()
                        if event.get("type") in {"error", "done"}:
                            return
            except Exception as exc:
                _logger.exception("Stream chat failed")
                error_payload = {"type": "error", "message": str(exc)}
                yield f"data: {json.dumps(error_payload, ensure_ascii=False)}\n\n".encode()

        return StreamingResponse(
            event_iterator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ============================================================================
    # 前端融合日志写入端点
    # ============================================================================
    @app.post("/api/fusion-log")
    def write_fusion_log(payload: dict) -> dict:
        """接收前端融合事件日志，写入 bi_fusion_debug_{date}.log"""
        import logging as _logging

        phase = payload.get("phase", "UNKNOWN")
        message = payload.get("message", "")
        detail = payload.get("detail", "")
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        log_line = f"{ts} | FUSION | {phase} | {message}"
        if detail:
            log_line += f" | detail={detail[:500]}"  # detail 太长则截断

        # 写入每日日志文件
        log_path = os.path.join(_log_dir, f"bi_fusion_debug_{datetime.now().strftime('%Y-%m-%d')}.log")
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(log_line + "\n")
        except Exception as exc:
            logger.warning(f"写入融合日志失败: {exc}")

        return {"status": "ok"}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8002")),
        reload=True,
        log_level="info"
    )
