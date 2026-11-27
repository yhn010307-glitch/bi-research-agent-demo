"""BI_Agent persistence/SSE adapter around GPT Researcher's two phases.

ResearchConductor -> context -> ReportGenerator follows agent.py at
3582a6841fe7dc801e2a34e34ee408641aea9bce. SQLite/session reuse and numeric
events adapt those boundaries to existing local clients.
"""
from __future__ import annotations

import asyncio
import logging

from src.agent.requests import ResearchRequest
from src.agent.source_inputs import bind_source_urls
from src.agent.research_conductor import ResearchConductor
from src.db import database as db
from src.db.models import IntentAnalysis, Outline, Section, SummaryStateOutput, TodoItem


def assert_writing_task(session_id, custom_prompt):
    """Product replay identity: a new writing request cannot reuse an old report."""
    tasks = db.get_working_memories(session_id, category="writing_task")
    stored = tasks[0].content if len(tasks) == 1 else ""
    if len(tasks) > 1 or stored != custom_prompt:
        raise ValueError("会话写作要求与已有记录不一致，请创建新会话")


def bind_writing_task(session_id, custom_prompt, *, allow_new=False):
    """Persist the existing request's writing requirements without replacing them."""
    if not allow_new:
        assert_writing_task(session_id, custom_prompt)
        return
    tasks = db.get_working_memories(session_id, category="writing_task")
    if tasks:
        assert_writing_task(session_id, custom_prompt)
    elif custom_prompt:
        db.create_working_memory(f"{session_id}:writing-task", session_id, "writing_task", custom_prompt)


class ResearchRuntime:
    def __init__(self, researcher):
        self.agent = researcher

    def events(self, topic, *, optional_review=False, custom_prompt=""):
        agent = self.agent
        if not isinstance(custom_prompt, str):
            raise ValueError("custom_prompt 必须为字符串")
        request = ResearchRequest(topic=topic, search_scope=agent.config.search_scope,
                                  source_urls=getattr(agent, "source_urls", []))
        topic = request.topic
        agent._ensure_db_init()
        # An automatically generated ID becomes a research source session once
        # this object conducts or replays research, as with an explicit ID.
        agent._source_session_id = agent.session_id
        existing = db.get_session_detail(agent.session_id)
        if existing:
            session = existing["session"]
            if session.topic != topic or session.search_scope != request.search_scope:
                raise ValueError("会话主题或来源范围与已有记录不一致")
            bind_source_urls(agent.session_id, request.source_urls, allow_new=session.status == "created")
            if session.status != "created":
                assert_writing_task(agent.session_id, custom_prompt)
            if session.status == "completed" and existing["report"]:
                from src.agent.research_state import load_archive
                from src.agent.research_conductor import format_evidence_context
                snapshot = db.get_evidence_state(agent.session_id)
                if snapshot is not None:
                    agent.evidence_session = load_archive(snapshot)
                    selected = set(agent.evidence_session.selected_context_ids)
                    agent.context = format_evidence_context([
                        c for c in agent.evidence_session.contexts if c.id in selected],
                        agent.evidence_session.reference_registry,
                        schema_version=getattr(agent.evidence_session, "schema_version", 1))
                # The enhanced path includes native MCP context (including
                # labelled model analysis), which is not an original-source
                # registry row. Replay the exact saved writer context.
                from src.agent.gpt_mcp.runtime import load_archive as load_tool_archive
                tool_archive = load_tool_archive(agent.session_id)
                if tool_archive is not None:
                    agent._mcp_archive = tool_archive
                    agent.context = tool_archive["research_context"]
                report = existing["report"]
                data = report.outline or {"title": topic, "sections": []}
                outline = Outline(title=data.get("title", topic), sections=[Section(
                    id=s.get("id", i), title=s.get("title", ""), order=s.get("order", i),
                    description=s.get("description"), content=s.get("content"),
                    status=s.get("status", "pending")) for i, s in enumerate(data.get("sections", []), 1)])
                todos = [TodoItem(id=i, title=t.title, intent=t.intent or "", query=t.query or topic,
                                  status=t.status, summary=t.summary) for i, t in enumerate(existing["tasks"], 1)]
                agent._last_result = SummaryStateOutput(report_markdown=report.content,
                    running_summary=report.content, todo_items=todos, outline=outline)
                yield {"type": "outline", "data": agent._serialize_outline(outline)}
                if snapshot is not None:
                    state = agent.evidence_session
                    from src.agent.report_structure import report_outcome
                    yield {"type": "report_outcome", "status": report_outcome(state.section_runs,
                           report=report.content, has_context=bool(state.selected_context_ids)),
                           "sections": [{"id": r["section_id"], "status": r["status"], "error": r["error"]}
                                        for r in state.section_runs]}
                yield {"type": "final_report", "report": report.content}
                from src.agent.gpt_review.runtime import load_archive as load_review, summary_event
                review_archive = load_review(agent.session_id)
                if review_archive is not None:
                    agent._gpt_review_archive = review_archive
                    yield summary_event(review_archive)
                yield {"type": "done"}
                return
            if session.status in {"running", "failed", "cancelled"}:
                raise ValueError("该会话已启动或已终止，请使用已有结果或创建新会话")
        else:
            db.create_session(agent.session_id, topic, request.search_scope)
            bind_source_urls(agent.session_id, request.source_urls, allow_new=True)
        bind_writing_task(agent.session_id, custom_prompt, allow_new=True)
        db.update_session_status(agent.session_id, "running")
        pending = []
        previous_retry = getattr(agent, "_llm_retry_callback", None)
        previous_token = getattr(agent, "_llm_token_callback", None)
        def retry(attempt, maximum, message):
            pending.append({"type": "retry_success" if message == "Retry succeeded" else "retry",
                            "attempt": attempt, "max_retries": maximum, "message": message})
        def tokens(incoming, outgoing, cost):
            pending.append({"type": "token_stats", "input_tokens": incoming,
                            "output_tokens": outgoing, "cost_usd": cost})
        agent.set_llm_retry_callback(retry)
        agent.set_llm_token_callback(tokens)
        def drain():
            while pending:
                yield pending.pop(0)
        completed = False
        persisting = False
        review_archive = None
        agent._gpt_review_archive = None
        try:
            yield {"type": "status", "message": "正在选择研究角色..."}
            agent._ensure_agent_role(topic)
            yield from drain()
            # The native ordinary research path uses the complete query; it
            # has no separate disease/brain-region JSON analysis stage.
            # This empty object only preserves current BI function signatures.
            intent = IntentAnalysis(topic=topic)
            conductor = ResearchConductor(agent).conduct_research(topic, intent)
            while True:
                try:
                    event = next(conductor)
                except StopIteration as finished:
                    todos, extractions, literatures = finished.value
                    break
                yield from drain()
                yield event
            yield from drain()
            # GPT's standard writer consumes context directly. The UI outline
            # is populated from the returned report, without a planning call.
            outline = Outline(title=topic, sections=[])
            yield {"type": "outline", "data": agent._serialize_outline(outline)}
            writing = agent._generate_report(topic, intent, outline, extractions, literatures,
                                             events=True, custom_prompt=custom_prompt)
            try:
                while True:
                    try:
                        event = next(writing)
                    except StopIteration as finished:
                        report = finished.value
                        break
                    yield from drain()
                    yield event
            finally:
                writing.close()
            yield from drain()
            yield {"type": "outline", "data": agent._serialize_outline(outline)}
            if agent.config.enable_gpt_review:
                from src.agent.gpt_review.runtime import events as review_events
                reviewing = review_events(agent, topic, report, custom_prompt)
                try:
                    while True:
                        try:
                            event = next(reviewing)
                        except StopIteration as finished:
                            report = finished.value
                            break
                        yield from drain()
                        yield event
                finally:
                    reviewing.close()
                review_archive = agent._gpt_review_archive
                judge_result = None
            elif (optional_review and agent.context
                    and getattr(getattr(agent, "evidence_session", None), "schema_version", 1) != 3):
                review = agent._review_report(topic, report, literatures)
                while True:
                    try:
                        event = next(review)
                    except StopIteration as finished:
                        report, judge_result = finished.value
                        break
                    yield from drain()
                    yield event
            else:
                judge_result = None
            state = getattr(agent, "evidence_session", None)
            from src.agent.report_structure import project_report_outline, report_outcome
            project_report_outline(report, outline)
            outline_json = agent._serialize_outline(outline)
            if state is not None:
                from src.agent.citation_registry import used_context_ids
                state.section_runs = [{"section_id": s.id, "title": s.title, "status": "completed", "error": "",
                                       "provided_numbers": [r["number"] for r in state.reference_registry]}
                                      for s in outline.sections]
                if getattr(state, "schema_version", 1) not in {2, 3} or not state.raw_answer:
                    state.raw_answer = getattr(agent, "_raw_report", "")
                if getattr(state, "schema_version", 1) == 3:
                    state.set_answer(report)
                else:
                    state.answer = report
                    state.used_context_ids = used_context_ids(report, state.reference_registry)
                yield {"type": "outline", "data": outline_json}
                yield {"type": "report_outcome", "status": report_outcome(state.section_runs,
                       report=report, has_context=bool(state.selected_context_ids)
                       if getattr(state, "schema_version", 1) == 3 else bool(agent.context)),
                       "sections": [{"id": r["section_id"], "status": r["status"], "error": r["error"]}
                                    for r in state.section_runs]}
            # SQLite adapts the upstream context -> completed report boundary:
            # report, memories and terminal state must become visible together.
            persisting = True
            db.finalize_research(agent.session_id, outline_json, report, agent.context,
                                 intent.keywords, judge_result,
                                 evidence_state=state.to_dict() if state is not None else None,
                                 **({"review_archive": review_archive} if review_archive is not None else {}))
            if review_archive is not None:
                review_archive["delivery_status"] = "saved"
            completed = True
            agent._last_result = SummaryStateOutput(report_markdown=report, running_summary=report,
                                                   todo_items=todos, outline=outline)
            yield from drain()
            yield {"type": "final_report", "report": report}
            if review_archive is not None:
                from src.agent.gpt_review.runtime import summary_event
                yield summary_event(review_archive)
            yield {"type": "done"}
        except (GeneratorExit, asyncio.CancelledError) as exc:
            if not completed:
                db.update_session_status(agent.session_id, "cancelled", "研究迭代器在完成前关闭")
                from src.agent.gpt_review.runtime import mark_undelivered
                mark_undelivered(agent, "cancelled", exc)
                state = getattr(agent, "evidence_session", None)
                if state is not None:
                    try:
                        if getattr(state, "schema_version", 1) not in {2, 3} or not state.raw_answer:
                            state.raw_answer = getattr(agent, "_raw_report", "")
                        db.save_evidence_state(agent.session_id, state.to_dict())
                    except Exception:
                        logging.getLogger(__name__).exception("Failed to archive cancelled research evidence")
            raise
        except Exception as exc:
            db.update_session_status(agent.session_id, "failed", str(exc))
            from src.agent.gpt_review.runtime import mark_undelivered
            mark_undelivered(agent, "failed", exc)
            state = getattr(agent, "evidence_session", None)
            if state is not None and not persisting:
                try:
                    if getattr(state, "schema_version", 1) not in {2, 3} or not state.raw_answer:
                        state.raw_answer = getattr(agent, "_raw_report", "")
                    db.save_evidence_state(agent.session_id, state.to_dict())
                except Exception:
                    logging.getLogger(__name__).exception("Failed to archive unsuccessful research evidence")
            # Provider usage may already be charged before parsing or writing
            # fails. Deliver these callbacks before run_stream emits its error.
            yield from drain()
            raise
        finally:
            agent.set_llm_retry_callback(previous_retry)
            agent.set_llm_token_callback(previous_token)
