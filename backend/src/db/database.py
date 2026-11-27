"""数据库连接和初始化模块."""

from __future__ import annotations

import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Generator, Optional

from sqlalchemy import func, update
from sqlmodel import Session, SQLModel, create_engine, select

from .models_db import SessionDB, TaskDB, ToolCallDB, ReportDB, ChatMessageDB, ResearchMemoryDB, WorkingMemoryDB, CamelReviewTraceDB


# =============================================================================
# 数据库路径配置
# =============================================================================

_backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_data_dir = os.path.join(_backend_dir, "data")
_db_path = os.path.join(_data_dir, "bi_agent.db")

os.makedirs(_data_dir, exist_ok=True)

DATABASE_URL = f"sqlite:///{_db_path}"

engine = create_engine(
    DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False},
)


# =============================================================================
# 初始化
# =============================================================================

def init_db() -> None:
    """初始化数据库，创建所有表."""
    SQLModel.metadata.create_all(engine)
    _migrate_add_section_index()


def _migrate_add_section_index() -> None:
    """给已有 reports 表加 section_index 列（仅在列不存在时执行）."""
    from sqlalchemy import text
    with get_session() as session:
        try:
            result = session.exec(text("PRAGMA table_info(reports)"))
            columns = [row[1] for row in result.fetchall()]
        except Exception:
            return
        if 'section_index' not in columns:
            try:
                session.exec(text("ALTER TABLE reports ADD COLUMN section_index TEXT"))
                session.commit()
            except Exception:
                pass


# =============================================================================
# 会话管理
# =============================================================================

def create_session(
    session_id: str,
    topic: str,
    search_scope: str = "all",
) -> SessionDB:
    """创建新会话（幂等：若已存在则直接返回）."""
    with get_session() as session:
        existing = session.get(SessionDB, session_id)
        if existing:
            return existing
        db_session = SessionDB(
            id=session_id,
            topic=topic,
            search_scope=search_scope,
            status="created",
        )
        session.add(db_session)
        session.commit()
        session.refresh(db_session)
        return db_session


def update_session_status(
    session_id: str,
    status: str,
    error_message: Optional[str] = None,
) -> Optional[SessionDB]:
    """更新会话状态."""
    with get_session() as session:
        db_session = session.get(SessionDB, session_id)
        if db_session:
            db_session.status = status
            db_session.updated_at = datetime.now()
            if status == "completed":
                db_session.completed_at = datetime.now()
            if error_message:
                db_session.error_message = error_message
            session.commit()
            session.refresh(db_session)
        return db_session


def update_session_tokens(
    session_id: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
) -> Optional[SessionDB]:
    """累加会话的 token 用量统计.

    此函数每次调用时累加（而非覆盖），以支持多次 LLM 调用的累计。

    Args:
        session_id: 会话 ID
        input_tokens: 本次调用的输入 token 数
        output_tokens: 本次调用的输出 token 数
        cost_usd: 本次调用的费用（美元）
    """
    with get_session() as session:
        # Research and follow-up chats can meter the same session concurrently.
        # Keep arithmetic inside one SQL statement so separate ORM snapshots
        # cannot overwrite one another; legacy NULL counters count as zero.
        result = session.exec(update(SessionDB).where(SessionDB.id == session_id).values(
            token_input=func.coalesce(SessionDB.token_input, 0) + input_tokens,
            token_output=func.coalesce(SessionDB.token_output, 0) + output_tokens,
            token_cost_usd=func.coalesce(SessionDB.token_cost_usd, 0.0) + cost_usd,
        ))
        if result.rowcount == 0:
            return None
        session.commit()
        return session.get(SessionDB, session_id)


def cancel_session(session_id: str) -> bool:
    """取消会话（将状态设为 cancelled）."""
    with get_session() as session:
        db_session = session.get(SessionDB, session_id)
        if db_session and db_session.status in ("created", "running"):
            db_session.status = "cancelled"
            db_session.updated_at = datetime.now()
            session.commit()
            return True
        return False


def get_session_by_id(session_id: str) -> Optional[SessionDB]:
    """根据ID获取会话."""
    with get_session() as session:
        return session.get(SessionDB, session_id)


# =============================================================================
# 任务管理
# =============================================================================

def create_task(
    session_id: str,
    title: str,
    intent: Optional[str] = None,
    query: Optional[str] = None,
) -> TaskDB:
    """创建新任务."""
    with get_session() as session:
        task = TaskDB(
            session_id=session_id,
            title=title,
            intent=intent,
            query=query,
            status="pending",
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        return task


def update_task_status(
    task_id: int,
    status: str,
    summary: Optional[str] = None,
    sources_summary: Optional[str] = None,
) -> Optional[TaskDB]:
    """更新任务状态."""
    with get_session() as session:
        task = session.get(TaskDB, task_id)
        if task:
            task.status = status
            if status == "completed":
                task.completed_at = datetime.now()
            if summary:
                task.summary = summary
            if sources_summary:
                task.sources_summary = sources_summary
            session.commit()
            session.refresh(task)
        return task


def get_tasks_by_session(session_id: str) -> list[TaskDB]:
    """获取会话的所有任务."""
    with get_session() as session:
        stmt = select(TaskDB).where(TaskDB.session_id == session_id)
        return list(session.exec(stmt).all())


# =============================================================================
# 工具调用记录
# =============================================================================

def create_tool_call(
    session_id: Optional[str] = None,
    task_id: Optional[int] = None,
    tool_name: str = "",
    tool_params: Optional[dict] = None,
    tool_result: Optional[Any] = None,
    duration_ms: Optional[int] = None,
    success: bool = True,
    error_message: Optional[str] = None,
    logical_call_id: Optional[str] = None,
    attempt_number: int = 1,
) -> Optional[ToolCallDB]:
    """记录工具调用."""
    # Log-only identifiers: no schema migration or provider request changes.
    # A repeated logical call may produce multiple distinct attempt records.
    tool_params = dict(tool_params or {})
    tool_params["_call_trace"] = {
        "logical_call_id": logical_call_id or uuid.uuid4().hex,
        "attempt_id": uuid.uuid4().hex,
        "attempt_number": attempt_number,
    }
    with get_session() as session:
        # 序列化参数和结果
        params_str = json.dumps(tool_params, ensure_ascii=False) if tool_params else None
        result_str = None
        if tool_result:
            if isinstance(tool_result, dict):
                result_str = json.dumps(tool_result, ensure_ascii=False)
            else:
                result_str = str(tool_result)[:2000]  # 截断

        call = ToolCallDB(
            session_id=session_id,
            task_id=task_id,
            tool_name=tool_name,
            tool_params=tool_params,
            tool_result=result_str,
            duration_ms=duration_ms,
            success=1 if success else 0,
            error_message=error_message,
        )
        session.add(call)
        session.commit()
        session.refresh(call)
        return call


def get_tool_calls_by_session(session_id: str) -> list[ToolCallDB]:
    """获取会话的所有工具调用记录."""
    with get_session() as session:
        stmt = select(ToolCallDB).where(ToolCallDB.session_id == session_id)
        return list(session.exec(stmt).all())


# =============================================================================
# 报告管理
# =============================================================================

def create_report(
    session_id: str,
    outline: Optional[dict] = None,
    content: Optional[str] = None,
    section_index: Optional[dict] = None,
) -> ReportDB:
    """创建研究报告."""
    with get_session() as session:
        report = ReportDB(
            session_id=session_id,
            outline=outline,
            content=content,
            section_index=section_index,
        )
        session.add(report)
        session.commit()
        session.refresh(report)
        return report


def get_report_by_session(session_id: str) -> Optional[ReportDB]:
    """获取会话的报告."""
    with get_session() as session:
        stmt = select(ReportDB).where(ReportDB.session_id == session_id)
        return session.exec(stmt).first()


# =============================================================================
# 章节索引构建
# =============================================================================

def build_section_index(content: str, outline: Optional[dict] = None) -> dict[str, dict]:
    """解析 markdown 内容，构建章节索引。

    扫描正文中的 H1 / H2 标题，按出现顺序建立 section_id → 位置映射。
    报告总标题、代码示例和书目不作为子章节。
    section_id 通过 outline 中的标题匹配获取；若 outline 为空则按顺序生成 s1, s2 ...

    返回结构：
        {
            "s1": {"title": "引言", "level": 1, "start_line": 1, "end_line": 10,
                   "char_start": 0, "char_end": 456},
            "s2": {"title": "方法", "level": 2, ...},
            ...
        }
    """
    import re

    from src.agent.citation_registry import _prose, _REFERENCE_HEADING
    heading_pattern = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+)$', re.MULTILINE)
    headings = []
    body_end = len(content)
    for m in heading_pattern.finditer(_prose(content)):
        if _REFERENCE_HEADING.fullmatch(content[m.start():m.end()].rstrip("\r")):
            body_end = m.start()
            break
        level = len(m.group(1))  # ## → 2, ### → 3
        if level > 2:
            continue
        # The mask locates structural headings; inline code is part of the
        # real label and must retain STORM's section-node identity.
        title = heading_pattern.match(content[m.start():m.end()])[2].strip()
        headings.append({
            "level": level,
            "title": title,
            "char_start": m.start(),
            "char_end": m.end(),
            "line_start": content[:m.start()].count('\n') + 1,
        })

    if not headings:
        return {}

    # 补充每节的 end（下一个标题的 char_start，或全文末尾）
    for i, h in enumerate(headings):
        if i + 1 < len(headings):
            h["char_end"] = headings[i + 1]["char_start"]
            h["end_line"] = content[:h["char_end"]].count('\n') + 1
        else:
            h["char_end"] = body_end
            h["end_line"] = content[:body_end].count('\n') + 1

    # 用 outline 建立 title → section_id 映射
    title_to_ids = {}
    if outline and "sections" in outline:
        for sec in outline["sections"]:
            title_to_ids.setdefault(sec.get("title", ""), []).append(sec.get("id", ""))

    # 按出现顺序分配 fallback id（当 outline 没有该标题时）
    fallback_counter = 1
    index: dict[str, dict] = {}
    for h in headings:
        # A report title must never consume a same-named child section's ID.
        if h["level"] == 1:
            continue
        matching = title_to_ids.get(h["title"], [])
        sec_id = matching.pop(0) if matching else None
        if not sec_id:
            reserved = {sec.get("id") for sec in (outline or {}).get("sections", [])}
            while f"s{fallback_counter}" in reserved or f"s{fallback_counter}" in index:
                fallback_counter += 1
            sec_id = f"s{fallback_counter}"
            fallback_counter += 1

        index[sec_id] = {
            "title": h["title"],
            "level": h["level"],
            "start_line": h["line_start"],
            "end_line": h["end_line"],
            "char_start": h["char_start"],
            "char_end": h["char_end"],
        }

    return index


def _updated_outline(previous: dict | None, old_content: str, content: str) -> dict:
    """Keep accepted chapter edits coherent with the existing Outline contract.

    This is local editing/persistence glue, not an additional writing stage.
    Match unchanged headings or an unchanged chapter body before reusing an ID;
    a newly inserted section must not inherit another section's description.
    """
    import copy
    import re
    from src.agent.citation_registry import _prose, strip_reference_section
    outline = copy.deepcopy(previous or {"title": "", "sections": []})
    old_body, body = strip_reference_section(old_content or ""), strip_reference_section(content)
    old_index, current_index = build_section_index(old_body, previous), build_section_index(body)
    chapters = [entry for entry in current_index.values() if entry["level"] == 2]
    heading = re.search(r"^ {0,3}#[ \t]+(.+)$", _prose(body), re.MULTILINE)
    if heading:
        outline["title"] = re.match(r"^ {0,3}#[ \t]+(.+)$",
            body[heading.start():heading.end()])[1].strip()
    old_sections = outline.get("sections", [])
    # Legacy plain-text reports can carry a planning outline without headings.
    if not chapters and not any(entry["level"] == 2 for entry in old_index.values()):
        return outline
    used_ids = set()
    available = list(old_sections)
    mapped = {}
    def chapter_body(text, entry):
        excerpt = text[entry["char_start"]:entry["char_end"]]
        return excerpt.partition("\n")[2].strip()
    old_entries = {str(key): entry for key, entry in old_index.items() if entry["level"] == 2}
    old_bodies = {}
    for section in old_sections:
        entry = old_entries.get(str(section.get("id")))
        if entry:
            old_bodies.setdefault(chapter_body(old_body, entry), []).append(section)
    bodies = [chapter_body(body, chapter) for chapter in chapters]
    # Match globally before headings: repeated titles can be deleted or renamed,
    # and must not steal a sibling's stable ID/description by their position.
    for number, chapter in enumerate(chapters):
        original = bodies[number]
        candidates = old_bodies.get(original, [])
        if original and bodies.count(original) == 1 and len(candidates) == 1:
            mapped[number] = candidates[0]
            available.remove(candidates[0])
            used_ids.add(candidates[0].get("id"))
    for number, chapter in enumerate(chapters):
        if number in mapped:
            continue
        title = chapter["title"]
        if (sum(section.get("title") == title for section in old_sections) != 1
                or sum(item["title"] == title for item in chapters) != 1):
            continue
        matched = next((section for section in available if section.get("title") == title), None)
        if matched is not None:
            mapped[number] = matched
            available.remove(matched)
            used_ids.add(matched.get("id"))
    next_id = max((section["id"] for section in old_sections if type(section.get("id")) is int), default=0) + 1
    sections = []
    for number, chapter in enumerate(chapters):
        section = copy.deepcopy(mapped.get(number, {}))
        if not section:
            while next_id in used_ids:
                next_id += 1
            section = {"id": next_id, "description": None, "status": "completed"}
            used_ids.add(next_id)
            next_id += 1
        section.update(title=chapter["title"], order=number + 1)
        if any("content" in old for old in old_sections):
            current_content = body[chapter["char_start"]:chapter["char_end"]].strip()
            old_entry = old_entries.get(str(section.get("id")))
            if old_entry is None or chapter_body(old_body, old_entry) != bodies[number]:
                section["status"] = "revised"
            section["content"] = current_content
        sections.append(section)
    outline["sections"] = sections
    return outline


def _normalize_evidence_state(value: Any) -> dict:
    """Validate GPT archives and continue decoding historical v1 snapshots."""
    from src.agent.research_state import load_archive
    if not isinstance(value, dict):
        raise ValueError("PaperQA 证据存档必须为对象")
    try:
        # A JSON round trip detaches caller-owned metadata and rejects values
        # that cannot be faithfully archived (including non-finite scores).
        plain = json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
        return load_archive(plain).to_dict()
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        raise ValueError(f"PaperQA 证据存档结构损坏：{exc}") from exc


def _evidence_metadata_key(evidence):
    return "gpt_research" if evidence.get("schema_version") in {2, 3} else "paperqa_evidence"


def _decode_evidence_metadata(metadata_json: str | None) -> tuple[dict, dict | None]:
    """Old metadata has no evidence key; malformed new data never falls back."""
    if metadata_json is None:
        return {}, None
    try:
        metadata = json.loads(metadata_json)
    except (TypeError, ValueError) as exc:
        raise ValueError("研究资料 metadata JSON 损坏") from exc
    if not isinstance(metadata, dict):
        raise ValueError("研究资料 metadata 必须为对象")
    keys = [key for key in ("gpt_research", "paperqa_evidence") if key in metadata]
    if len(keys) > 1:
        raise ValueError("Conflicting research snapshot versions")
    if not keys:
        return metadata, None
    return metadata, _normalize_evidence_state(metadata[keys[0]])


def _stored_evidence(session: Session, session_id: str):
    memories = session.exec(select(WorkingMemoryDB).where(
        WorkingMemoryDB.session_id == session_id,
        WorkingMemoryDB.category == "context",
    ).order_by(WorkingMemoryDB.created_at.desc(), WorkingMemoryDB.id.desc())).all()
    for memory in memories:
        metadata, evidence = _decode_evidence_metadata(memory.metadata_json)
        if evidence is not None:
            return memory, metadata, evidence
    return None, {}, None


def get_evidence_state(session_id: str) -> dict | None:
    """Restore this session's complete evidence snapshot, without display cuts.

    PaperQA's PQASession preserves Context -> Text -> Doc relationships. Its
    AnswerResponse strips text for display; this SQLite archive deliberately
    keeps originals and metadata so display filtering cannot erase provenance.
    """
    with get_session() as session:
        return _stored_evidence(session, session_id)[2]


def stored_report_outcome(content: str | None, evidence: dict | None) -> str | None:
    """Expose the runtime's archived execution outcome, never a quality score.

    Legacy reports without a research archive have no recorded outcome. Use
    the same selected-context and section-run inputs as completed SSE replay;
    headings and report wording must not invent a result for an old record.
    """
    if content is None or evidence is None:
        return None
    from src.agent.report_structure import report_outcome
    return report_outcome(evidence["section_runs"], report=content,
                          has_context=bool(evidence["selected_context_ids"]))


def save_evidence_state(session_id: str, evidence_state: dict) -> dict:
    """Archive a failed/in-progress evidence attempt without creating a report.

    Execution state belongs to ResearchRuntime. A completed archive is immutable
    through this diagnostic path; accepted report edits use update_report.
    """
    import uuid
    evidence = _normalize_evidence_state(evidence_state)
    with get_session() as session:
        research_session = session.get(SessionDB, session_id)
        if research_session is None:
            raise ValueError("研究会话不存在")
        if research_session.status == "completed":
            raise ValueError("已完成研究的证据存档不能被失败记录覆盖")
        memory, metadata, _ = _stored_evidence(session, session_id)
        if memory is None:
            memory = session.exec(select(WorkingMemoryDB).where(
                WorkingMemoryDB.session_id == session_id,
                WorkingMemoryDB.category == "context",
            ).order_by(WorkingMemoryDB.created_at.desc(), WorkingMemoryDB.id.desc())).first()
            if memory is None:
                memory = WorkingMemoryDB(memory_id=f"wm-{uuid.uuid4().hex}",
                    session_id=session_id, category="context", content="", title=research_session.topic)
            metadata, _ = _decode_evidence_metadata(memory.metadata_json)
        metadata[_evidence_metadata_key(evidence)] = evidence
        memory.metadata_json = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        memory.updated_at = datetime.now()
        session.add(memory)
        session.commit()
        return evidence


def _answer_evidence_state(evidence: dict, content: str) -> dict:
    from src.agent.citation_registry import strip_reference_section, used_context_ids
    evidence = dict(evidence)
    evidence["answer"] = content
    if evidence.get("schema_version") == 3:
        from src.agent.gpt_source_observer import observe_report_sources
        evidence["citation_observation"] = observe_report_sources(content, evidence["reference_registry"])
        evidence["used_context_ids"] = list(evidence["citation_observation"]["used_context_ids"])
    else:
        evidence["used_context_ids"] = used_context_ids(
            strip_reference_section(content), evidence["reference_registry"])
    return _normalize_evidence_state(evidence)


def update_report(
    session_id: str,
    content: str,
    section_index: Optional[dict[str, dict]] = None,
) -> Optional[ReportDB]:
    """更新报告内容和章节索引（持久化）.

    如果 section_index 为 None，会根据 content 自动重建索引。

    用于：用户每次确认修订后，把前端最新 reportContent 写回数据库。
    """
    with get_session() as session:
        stmt = select(ReportDB).where(ReportDB.session_id == session_id)
        report = session.exec(stmt).first()
        if not report:
            return None

        previous_content = report.content
        updated_outline = _updated_outline(report.outline, previous_content or "", content)
        evidence_memory, evidence_metadata, evidence = _stored_evidence(session, session_id)
        if evidence is not None:
            from src.agent.citation_registry import finalize_registry_report
            if evidence.get("schema_version") != 3:
                content = finalize_registry_report(content, evidence["reference_registry"])
                updated_outline = _updated_outline(report.outline, previous_content or "", content)
            else:
                evidence = dict(evidence)
                evidence["section_runs"] = [{"section_id": section["id"], "title": section["title"],
                    "status": "completed", "error": "",
                    "provided_numbers": [row["number"] for row in evidence["reference_registry"]]}
                    for section in updated_outline.get("sections", [])]
            # User acceptance changes the formatted answer, not the original
            # model output or its registered source/summary/question objects.
            evidence_metadata[_evidence_metadata_key(evidence)] = _answer_evidence_state(evidence, content)
            evidence_memory.metadata_json = json.dumps(evidence_metadata, ensure_ascii=False, allow_nan=False)
            evidence_memory.updated_at = datetime.now()
            session.add(evidence_memory)

        changed = report.content != content
        outline_changed = report.outline != updated_outline
        report.outline = updated_outline
        report.content = content
        actual_index = build_section_index(content, report.outline)
        if section_index is not None and section_index != actual_index:
            raise ValueError("提交的章节索引与当前正文不一致")
        report.section_index = actual_index

        if changed or outline_changed:
            # Local persistence adapter: all report snapshots must refer to the
            # current report consumed by upstream ChatAgentWithMemory.
            for memory in session.exec(select(WorkingMemoryDB).where(
                WorkingMemoryDB.session_id == session_id,
                WorkingMemoryDB.category == "section",
            )).all():
                if memory.section_id == "full_report" or memory.content == previous_content:
                    memory.content = content
                    memory.summary = content[:300]
                    memory.updated_at = datetime.now()
                    session.add(memory)
            for memory in session.exec(select(ResearchMemoryDB).where(
                ResearchMemoryDB.session_id == session_id,
                ResearchMemoryDB.memory_type == "research",
            )).all():
                memory.content = content
                memory.summary = content[:300]
                memory.updated_at = datetime.now()
                metadata = json.loads(memory.metadata_json) if memory.metadata_json is not None else {}
                if not isinstance(metadata, dict):
                    raise ValueError("研究记忆 metadata 必须为对象")
                metadata["outline"] = report.outline
                memory.metadata_json = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
                session.add(memory)
            for memory in session.exec(select(WorkingMemoryDB).where(
                WorkingMemoryDB.session_id == session_id,
                WorkingMemoryDB.category == "outline",
            )).all():
                memory.content = json.dumps(report.outline, ensure_ascii=False)
                memory.updated_at = datetime.now()
                session.add(memory)
        if changed:
            # Scores describe one exact text, never a later revision.
            for name in ReportDB.model_fields:
                if name.startswith("judge_"):
                    setattr(report, name, None)
        session.add(report)
        session.commit()
        session.refresh(report)
        return report


def _set_judge_fields(report: ReportDB, judge_result: Any) -> None:
    for target, source in (
        ("correctness", "correctness"), ("clarity", "clarity"),
        ("relevance", "relevance"), ("completeness", "completeness"),
        ("citation", "citation"), ("weighted_total", "weighted_total"),
        ("verdict", "verdict"), ("status", "judge_status"),
        ("prompt_version", "prompt_version"), ("reasoning", "reasoning"),
    ):
        setattr(report, "judge_" + target, getattr(judge_result, source, None))
    issues = getattr(judge_result, "issues", []) or []
    report.judge_issues_json = json.dumps(issues, ensure_ascii=False) if issues else None
    report.judge_scored_at = datetime.now()


def finalize_research(
    session_id: str, outline_json: dict, report: str, context: str,
    intent_keywords: list[str], judge_result: Any = None,
    *, evidence_state: dict | None = None, review_archive: dict | None = None,
) -> ReportDB:
    """Persist one completed research result atomically.

    GPT Researcher's research -> context -> report boundary is retained. The
    report, SQLite memory snapshots and terminal state are a local adapter and
    must commit together so a failed save cannot expose a completed report.
    """
    import uuid
    archived_evidence = None
    if evidence_state is not None:
        archived_evidence = _answer_evidence_state(_normalize_evidence_state(evidence_state), report)
    with get_session() as session:
        research_session = session.get(SessionDB, session_id)
        if research_session is None:
            raise ValueError("研究会话不存在")
        if session.exec(select(ReportDB).where(ReportDB.session_id == session_id)).first():
            raise ValueError("研究报告已保存，请使用已有结果")
        saved = ReportDB(session_id=session_id, outline=outline_json, content=report,
                         section_index=build_section_index(report, outline_json))
        if judge_result is not None:
            _set_judge_fields(saved, judge_result)
        session.add(saved)
        session.add(ResearchMemoryDB(
            memory_id=f"research-{uuid.uuid4().hex}", session_id=session_id,
            memory_type="research", content=report, title=f"研究报告：{research_session.topic}",
            summary=report[:300], tags_json=json.dumps(intent_keywords, ensure_ascii=False),
            metadata_json=json.dumps({"outline": outline_json}, ensure_ascii=False),
        ))
        for category, content in (("section", report),
                                  ("outline", json.dumps(outline_json, ensure_ascii=False)),
                                  ("context", context)):
            session.add(WorkingMemoryDB(
                memory_id=f"wm-{uuid.uuid4().hex}", session_id=session_id,
                category=category, content=content, title=research_session.topic,
                section_id="full_report" if category == "section" else None,
                metadata_json=(json.dumps({_evidence_metadata_key(archived_evidence): archived_evidence},
                                          ensure_ascii=False, allow_nan=False)
                               if category == "context" and archived_evidence is not None else None),
            ))
        if review_archive is not None:
            # The final review snapshot and report commit together; preliminary
            # review acceptance alone must never imply a saved report.
            review_content = json.dumps({**review_archive, "delivery_status": "saved"},
                                        ensure_ascii=False, allow_nan=False)
            rows = list(session.exec(select(WorkingMemoryDB).where(
                WorkingMemoryDB.session_id == session_id,
                WorkingMemoryDB.category == "gpt_report_review")).all())
            if len(rows) > 1:
                raise ValueError("报告审阅存档不唯一")
            if rows:
                rows[0].content = review_content
                session.add(rows[0])
            else:
                session.add(WorkingMemoryDB(memory_id=f"{session_id}:gpt-review",
                    session_id=session_id, category="gpt_report_review", content=review_content))
        research_session.status = "completed"
        research_session.error_message = None
        research_session.completed_at = datetime.now()
        research_session.updated_at = research_session.completed_at
        session.add(research_session)
        session.commit()
        session.refresh(saved)
        return saved


def upsert_judge_score(
    session_id: str,
    judge_result: Any,
) -> Optional[ReportDB]:
    """写入或更新 LLM Judge 评分（方向 A v3.0）.

    只更新评分字段，不触碰 content / outline。

    Args:
        session_id: 会话 ID
        judge_result: LLMJudge.judge() 返回的 JudgeOutput dataclass

    Returns:
        更新后的 ReportDB 或 None（session 不存在时）
    """
    import json as _json

    with get_session() as session:
        stmt = select(ReportDB).where(ReportDB.session_id == session_id)
        report = session.exec(stmt).first()
        if not report:
            return None

        _set_judge_fields(report, judge_result)

        session.commit()
        session.refresh(report)
        return report


def get_session_detail(session_id: str) -> Optional[dict]:
    """获取会话的完整数据（会话 + 任务 + 工具调用 + 报告）.

    用于一次性查询某个会话的所有相关数据。

    Args:
        session_id: 会话 ID

    Returns:
        包含会话、任务列表、工具调用列表、报告的字典
        如果会话不存在返回 None
    """
    with get_session() as session:
        # 查询会话
        session_data = session.get(SessionDB, session_id)
        if not session_data:
            return None

        # 查询任务
        tasks_stmt = select(TaskDB).where(TaskDB.session_id == session_id)
        tasks = list(session.exec(tasks_stmt).all())

        # 查询工具调用
        calls_stmt = select(ToolCallDB).where(ToolCallDB.session_id == session_id)
        calls = list(session.exec(calls_stmt).all())

        # 查询报告
        report_stmt = select(ReportDB).where(ReportDB.session_id == session_id)
        report = session.exec(report_stmt).first()

        return {
            "session": session_data,
            "tasks": tasks,
            "tool_calls": calls,
            "report": report,
            "summary": {
                "task_count": len(tasks),
                "tool_call_count": len(calls),
                "llm_calls": sum(1 for c in calls if c.tool_name == "llm"),
                "rag_calls": sum(1 for c in calls if c.tool_name == "rag"),
                "web_calls": sum(1 for c in calls if c.tool_name == "web"),
            }
        }


def list_sessions(limit: int = 50, offset: int = 0) -> list[SessionDB]:
    """列出最近的会话（按时间倒序）."""
    with get_session() as session:
        stmt = select(SessionDB).order_by(SessionDB.created_at.desc()).limit(limit).offset(offset)
        return list(session.exec(stmt).all())


# =============================================================================
# 工具函数
# =============================================================================

@contextmanager
def get_session() -> Generator[Session, None, None]:
    """获取数据库会话的上下文管理器."""
    with Session(engine) as session:
        yield session


def get_db_path() -> str:
    """获取数据库文件路径."""
    return _db_path


# =============================================================================
# 聊天消息管理 - Stage 8
# =============================================================================

def create_chat_message(
    session_id: str,
    role: str,
    content: str,
    message_type: str = "chat",
    metadata: Optional[dict] = None,
) -> ChatMessageDB:
    """创建聊天消息."""
    import json as _json
    with get_session() as session:
        message = ChatMessageDB(
            session_id=session_id,
            role=role,
            content=content,
            message_type=message_type,
            metadata_json=_json.dumps(metadata) if metadata else None,
        )
        session.add(message)
        session.commit()
        session.refresh(message)
        return message


def get_chat_messages(session_id: str, limit: int = 100) -> list[ChatMessageDB]:
    """获取会话的聊天消息."""
    with get_session() as session:
        stmt = (
            select(ChatMessageDB)
            .where(ChatMessageDB.session_id == session_id)
            .order_by(ChatMessageDB.created_at.desc())
            .limit(limit)
        )
        return list(reversed(session.exec(stmt).all()))


def clear_chat_messages(session_id: str) -> int:
    """清空会话的聊天消息."""
    with get_session() as session:
        stmt = select(ChatMessageDB).where(ChatMessageDB.session_id == session_id)
        messages = list(session.exec(stmt).all())
        for msg in messages:
            session.delete(msg)
        session.commit()
        return len(messages)


# =============================================================================
# 研究记忆管理 - Stage 8
# =============================================================================

def create_research_memory(
    memory_id: str,
    session_id: str,
    memory_type: str,
    content: str,
    title: str = "",
    summary: str = "",
    tags: Optional[list[str]] = None,
    relevance_score: float = 0.0,
    metadata: Optional[dict] = None,
    memory_category: str = "episodic",
) -> ResearchMemoryDB:
    """创建研究记忆."""
    import json as _json
    with get_session() as session:
        memory = ResearchMemoryDB(
            memory_id=memory_id,
            session_id=session_id,
            memory_type=memory_type,
            memory_category=memory_category,
            content=content,
            title=title,
            summary=summary,
            tags_json=_json.dumps(tags) if tags else None,
            relevance_score=relevance_score,
            metadata_json=_json.dumps(metadata) if metadata else None,
        )
        session.add(memory)
        session.commit()
        session.refresh(memory)
        return memory


def get_research_memories(
    session_id: str,
    memory_type: Optional[str] = None,
    limit: int = 50,
) -> list[ResearchMemoryDB]:
    """获取会话的研究记忆."""
    import json as _json
    with get_session() as session:
        stmt = select(ResearchMemoryDB).where(ResearchMemoryDB.session_id == session_id)
        if memory_type:
            stmt = stmt.where(ResearchMemoryDB.memory_type == memory_type)
        stmt = stmt.order_by(ResearchMemoryDB.created_at.desc()).limit(limit)
        return list(reversed(session.exec(stmt).all()))


def search_research_memories(query: str, session_id: Optional[str] = None, limit: int = 10) -> list[ResearchMemoryDB]:
    """搜索研究记忆（关键词匹配）."""
    import json as _json
    with get_session() as session:
        stmt = select(ResearchMemoryDB)
        if session_id:
            stmt = stmt.where(ResearchMemoryDB.session_id == session_id)
        all_memories = list(session.exec(stmt).all())

    query_lower = query.lower()
    scored = []
    for m in all_memories:
        score = 0.0
        if query_lower in m.content.lower():
            score += 1.0
        if query_lower in m.title.lower():
            score += 0.5
        if score > 0:
            m.relevance_score = score
            scored.append(m)

    scored.sort(key=lambda x: x.relevance_score, reverse=True)
    return scored[:limit]


def get_memory_by_id(memory_id: str) -> Optional[ResearchMemoryDB]:
    """根据 memory_id 获取记忆."""
    with get_session() as session:
        stmt = select(ResearchMemoryDB).where(ResearchMemoryDB.memory_id == memory_id)
        return session.exec(stmt).first()


def clear_research_memories(session_id: str) -> int:
    """清空会话的研究记忆."""
    with get_session() as session:
        stmt = select(ResearchMemoryDB).where(ResearchMemoryDB.session_id == session_id)
        memories = list(session.exec(stmt).all())
        for m in memories:
            session.delete(m)
        session.commit()
        return len(memories)


# =============================================================================
# 工作记忆管理 - Stage 8.2
# =============================================================================

def create_working_memory(
    memory_id: str,
    session_id: str,
    category: str,
    content: str,
    title: str = "",
    summary: str = "",
    section_id: Optional[str] = None,
    tags: Optional[list[str]] = None,
    metadata: Optional[dict] = None,
) -> WorkingMemoryDB:
    """创建工作记忆.

    Args:
        memory_id: 业务 ID
        session_id: 会话 ID
        category: 内容类别（section/question/answer/outline）
        content: 内容
        title: 标题
        summary: 摘要
        section_id: 关联的章节 ID
        tags: 标签
        metadata: 元数据
    """
    import json as _json
    with get_session() as session:
        memory = WorkingMemoryDB(
            memory_id=memory_id,
            session_id=session_id,
            category=category,
            section_id=section_id,
            title=title,
            content=content,
            summary=summary,
            tags_json=_json.dumps(tags) if tags else None,
            metadata_json=_json.dumps(metadata) if metadata else None,
        )
        session.add(memory)
        session.commit()
        session.refresh(memory)
        return memory


def get_working_memories(session_id: str, category: Optional[str] = None) -> list[WorkingMemoryDB]:
    """获取会话的工作记忆.

    Args:
        session_id: 会话 ID
        category: 可选，按类别过滤（section/question/answer/outline）

    Returns:
        工作记忆列表（按创建时间正序）
    """
    with get_session() as session:
        stmt = select(WorkingMemoryDB).where(WorkingMemoryDB.session_id == session_id)
        if category:
            stmt = stmt.where(WorkingMemoryDB.category == category)
        stmt = stmt.order_by(WorkingMemoryDB.created_at.asc())
        return list(session.exec(stmt).all())


def get_working_memory_by_section(session_id: str, section_id: str) -> Optional[WorkingMemoryDB]:
    """根据章节 ID 获取工作记忆."""
    with get_session() as session:
        stmt = select(WorkingMemoryDB).where(
            WorkingMemoryDB.session_id == session_id,
            WorkingMemoryDB.section_id == section_id,
        )
        return session.exec(stmt).first()


def update_working_memory(
    memory_id: str,
    content: Optional[str] = None,
    title: Optional[str] = None,
    summary: Optional[str] = None,
) -> Optional[WorkingMemoryDB]:
    """更新工作记忆内容."""
    with get_session() as session:
        stmt = select(WorkingMemoryDB).where(WorkingMemoryDB.memory_id == memory_id)
        memory = session.exec(stmt).first()
        if memory:
            if content is not None:
                memory.content = content
            if title is not None:
                memory.title = title
            if summary is not None:
                memory.summary = summary
            memory.updated_at = datetime.now()
            session.commit()
            session.refresh(memory)
        return memory


def clear_working_memories(session_id: str) -> int:
    """清空会话的工作记忆."""
    with get_session() as session:
        stmt = select(WorkingMemoryDB).where(WorkingMemoryDB.session_id == session_id)
        memories = list(session.exec(stmt).all())
        for m in memories:
            session.delete(m)
        session.commit()
        return len(memories)


def get_or_create_working_memory(
    session_id: str,
    category: str,
    section_id: Optional[str] = None,
    default_content: str = "",
    default_title: str = "",
) -> WorkingMemoryDB:
    """获取或创建工作记忆（如果不存在则创建）."""
    import json as _json
    with get_session() as session:
        stmt = select(WorkingMemoryDB).where(WorkingMemoryDB.session_id == session_id)
        if section_id:
            stmt = stmt.where(WorkingMemoryDB.section_id == section_id)
        else:
            stmt = stmt.where(WorkingMemoryDB.category == category)
        existing = session.exec(stmt).first()

        if existing:
            return existing

        memory_id = f"wm-{category}-{section_id or 'default'}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
        memory = WorkingMemoryDB(
            memory_id=memory_id,
            session_id=session_id,
            category=category,
            section_id=section_id,
            title=default_title,
            content=default_content,
            summary=default_content[:200] if default_content else "",
        )
        session.add(memory)
        session.commit()
        session.refresh(memory)
        return memory


def list_sessions_with_stats(limit: int = 50) -> list[dict]:
    """列出所有会话（带记忆统计）

    每个会话聚合：
    - 情景记忆数（research_memories category=episodic）
    - 工作记忆数（working_memories）
    - 报告字数（reports 表）
    - 最后一条对话内容
    - 问答对数量
    """
    from sqlmodel import func as _func

    with get_session() as _sess:
        stmt = select(SessionDB).order_by(SessionDB.updated_at.desc()).limit(limit)
        sessions = list(_sess.exec(stmt).all())
        ids = [row.id for row in sessions]
        # Load this page's report/status inputs in two batches. In particular,
        # do not add an evidence query (or load memory.content) for every card.
        reports = {row.session_id: row for row in _sess.exec(
            select(ReportDB).where(ReportDB.session_id.in_(ids))).all()} if ids else {}
        archived_rows = _sess.exec(select(
            WorkingMemoryDB.session_id, WorkingMemoryDB.metadata_json,
        ).where(WorkingMemoryDB.session_id.in_(ids),
                WorkingMemoryDB.category == "context").order_by(
                    WorkingMemoryDB.created_at.desc(), WorkingMemoryDB.id.desc(),
                )).all() if ids else []
    evidence_by_session = {}
    for sid, metadata_json in archived_rows:
        if sid in evidence_by_session:
            continue
        _, evidence = _decode_evidence_metadata(metadata_json)
        if evidence is not None:
            evidence_by_session[sid] = evidence

    result = []
    for s in sessions:
        sid = s.id

        # 聊天消息总数（用于次级排序：频率高的排前面）
        chat_count = 0
        with get_session() as _cc:
            cc_stmt = select(_func.count(ChatMessageDB.id)).where(
                ChatMessageDB.session_id == sid
            )
            chat_count = _cc.exec(cc_stmt).one_or_none() or 0

        # 情景记忆数
        episodic_count = 0
        with get_session() as _ms:
            e_stmt = select(_func.count(ResearchMemoryDB.id)).where(
                ResearchMemoryDB.session_id == sid,
                ResearchMemoryDB.memory_category == "episodic",
            )
            episodic_count = _ms.exec(e_stmt).one_or_none() or 0

        # 工作记忆数
        working_count = 0
        with get_session() as _ws:
            w_stmt = select(_func.count(WorkingMemoryDB.id)).where(
                WorkingMemoryDB.session_id == sid
            )
            working_count = _ws.exec(w_stmt).one_or_none() or 0

        # 报告字数
        report = reports.get(sid)
        report_chars = len(report.content) if report and report.content else 0

        # 最后一条对话
        last_msg_content = None
        last_msg_role = None
        with get_session() as _cs:
            m_stmt = select(ChatMessageDB).where(
                ChatMessageDB.session_id == sid
            ).order_by(ChatMessageDB.created_at.desc()).limit(1)
            last_msgs = list(_cs.exec(m_stmt).all())
            if last_msgs:
                last_msg_content = last_msgs[0].content[:200]
                last_msg_role = last_msgs[0].role

        # 问答对数
        qa_count = 0
        with get_session() as _qs:
            q_stmt = select(_func.count(ResearchMemoryDB.id)).where(
                ResearchMemoryDB.session_id == sid,
                ResearchMemoryDB.memory_type.in_(["question", "answer"]),
            )
            qa_count = _qs.exec(q_stmt).one_or_none() or 0

        result.append({
            "id": sid,
            "topic": s.topic,
            "status": s.status,
            "report_outcome": stored_report_outcome(
                report.content if report else None, evidence_by_session.get(sid)),
            "created_at": str(s.created_at) if s.created_at else None,
            "updated_at": str(s.updated_at) if s.updated_at else None,
            "completed_at": str(s.completed_at) if s.completed_at else None,
            "stats": {
                "episodic_count": episodic_count,
                "working_count": working_count,
                "report_chars": report_chars,
                "qa_count": qa_count,
                "chat_count": chat_count,
                "last_message": last_msg_content,
                "last_message_role": last_msg_role,
            },
            "token_input": getattr(s, 'token_input', 0) or 0,
            "token_output": getattr(s, 'token_output', 0) or 0,
            "token_cost_usd": getattr(s, 'token_cost_usd', 0.0) or 0.0,
        })

    return result


def delete_session(session_id: str) -> dict:
    """删除会话及其所有关联数据"""
    from sqlmodel import delete as _del
    with get_session() as _sess:
        # Tool calls may reference tasks; clear them before their parent rows.
        _sess.exec(_del(ToolCallDB).where(ToolCallDB.session_id == session_id))
        _sess.exec(_del(TaskDB).where(TaskDB.session_id == session_id))
        # 删除聊天消息
        _sess.exec(_del(ChatMessageDB).where(ChatMessageDB.session_id == session_id))

        # 删除情景记忆
        _sess.exec(_del(ResearchMemoryDB).where(ResearchMemoryDB.session_id == session_id))

        # 删除工作记忆
        _sess.exec(_del(WorkingMemoryDB).where(WorkingMemoryDB.session_id == session_id))

        # 删除报告
        _sess.exec(_del(ReportDB).where(ReportDB.session_id == session_id))

        # 删除 CAMEL 评审追踪
        _sess.exec(_del(CamelReviewTraceDB).where(CamelReviewTraceDB.session_id == session_id))

        # 删除会话记录
        _sess.exec(_del(SessionDB).where(SessionDB.id == session_id))

        _sess.commit()
    return {"deleted": session_id}


# =============================================================================
# CAMEL 双 Agent 评审追踪 — S11.沙箱-5+6 生产集成
# =============================================================================

def create_camel_review_trace(
    session_id: str,
    topic: str,
    round_num: int = 1,
    difficulty: str = "",
    camel_mode: str = "real_llm",
    reviewer_scores: Optional[dict] = None,
    reviewer_issues: Optional[list] = None,
    reviewer_llm_model: Optional[str] = None,
    reviewer_duration_ms: Optional[int] = None,
    reviewer_retries: int = 0,
    author_revision_len: Optional[int] = None,
    author_revision_len_before: Optional[int] = None,
    author_llm_model: Optional[str] = None,
    author_duration_ms: Optional[int] = None,
    author_retries: int = 0,
    judge_scores: Optional[dict] = None,
    judge_model: Optional[str] = None,
    fallback_triggered: bool = False,
    fallback_reason: Optional[str] = None,
    report_before: Optional[str] = None,
    report_after: Optional[str] = None,
    token_input: int = 0,
    token_output: int = 0,
    token_cost_usd: float = 0.0,
) -> CamelReviewTraceDB:
    """创建 CAMEL 评审追踪记录（S11.沙箱-5+6 生产集成）

    Args:
        session_id: 会话 ID（唯一约束）
        topic: 研究主题
        round_num: 第几轮 CAMEL 迭代
        reviewer_scores: Reviewer 评分 dict {structure_score, logic_score, citation_score, total_score, verdict}
        reviewer_issues: Reviewer issues 列表
        fallback_triggered: L4 兜底是否触发
        fallback_reason: 兜底原因
        report_before: Review 前报告内容
        report_after: Author 修订后报告内容
        token_*: Token 统计
    """
    import json as _json
    from .models_db import CamelReviewTraceDB

    issues_json = _json.dumps(reviewer_issues, ensure_ascii=False) if reviewer_issues else None

    reviewer_structure = reviewer_scores.get("structure_score") if reviewer_scores else None
    reviewer_logic = reviewer_scores.get("logic_score") if reviewer_scores else None
    reviewer_citation = reviewer_scores.get("citation_score") if reviewer_scores else None
    reviewer_total = reviewer_scores.get("total_score") if reviewer_scores else None
    reviewer_verdict = reviewer_scores.get("verdict") if reviewer_scores else None

    judge_structure = judge_scores.get("structure") if judge_scores else None
    judge_logic = judge_scores.get("logic") if judge_scores else None
    judge_citation = judge_scores.get("citation") if judge_scores else None
    judge_coverage = judge_scores.get("coverage") if judge_scores else None
    judge_clarity = judge_scores.get("clarity") if judge_scores else None
    judge_total = judge_scores.get("total") if judge_scores else None
    judge_comments = judge_scores.get("comments") if judge_scores else None

    with get_session() as session:
        # 覆盖式写入（同一 session_id 重复 CAMEL 评审时）
        existing = session.exec(
            select(CamelReviewTraceDB).where(CamelReviewTraceDB.session_id == session_id)
        ).first()

        if existing:
            # 更新
            for k, v in [
                ("round_num", round_num),
                ("difficulty", difficulty),
                ("camel_mode", camel_mode),
                ("reviewer_structure_score", reviewer_structure),
                ("reviewer_logic_score", reviewer_logic),
                ("reviewer_citation_score", reviewer_citation),
                ("reviewer_verdict", reviewer_verdict),
                ("reviewer_total_score", reviewer_total),
                ("reviewer_issues_json", issues_json),
                ("reviewer_llm_model", reviewer_llm_model),
                ("reviewer_duration_ms", reviewer_duration_ms),
                ("reviewer_retries", reviewer_retries),
                ("author_revision_len", author_revision_len),
                ("author_revision_len_before", author_revision_len_before),
                ("author_llm_model", author_llm_model),
                ("author_duration_ms", author_duration_ms),
                ("author_retries", author_retries),
                ("judge_structure", judge_structure),
                ("judge_logic", judge_logic),
                ("judge_citation", judge_citation),
                ("judge_coverage", judge_coverage),
                ("judge_clarity", judge_clarity),
                ("judge_total", judge_total),
                ("judge_comments", judge_comments),
                ("judge_model", judge_model),
                ("fallback_triggered", fallback_triggered),
                ("fallback_reason", fallback_reason),
                ("report_before_review", report_before),
                ("report_after_revision", report_after),
                ("token_input", token_input),
                ("token_output", token_output),
                ("token_cost_usd", token_cost_usd),
            ]:
                setattr(existing, k, v)
            session.add(existing)
            session.commit()
            session.refresh(existing)
            return existing
        else:
            trace = CamelReviewTraceDB(
                session_id=session_id,
                topic=topic,
                round_num=round_num,
                difficulty=difficulty,
                camel_mode=camel_mode,
                reviewer_structure_score=reviewer_structure,
                reviewer_logic_score=reviewer_logic,
                reviewer_citation_score=reviewer_citation,
                reviewer_verdict=reviewer_verdict,
                reviewer_total_score=reviewer_total,
                reviewer_issues_json=issues_json,
                reviewer_llm_model=reviewer_llm_model,
                reviewer_duration_ms=reviewer_duration_ms,
                reviewer_retries=reviewer_retries,
                author_revision_len=author_revision_len,
                author_revision_len_before=author_revision_len_before,
                author_llm_model=author_llm_model,
                author_duration_ms=author_duration_ms,
                author_retries=author_retries,
                judge_structure=judge_structure,
                judge_logic=judge_logic,
                judge_citation=judge_citation,
                judge_coverage=judge_coverage,
                judge_clarity=judge_clarity,
                judge_total=judge_total,
                judge_comments=judge_comments,
                judge_model=judge_model,
                fallback_triggered=fallback_triggered,
                fallback_reason=fallback_reason,
                report_before_review=report_before,
                report_after_revision=report_after,
                token_input=token_input,
                token_output=token_output,
                token_cost_usd=token_cost_usd,
            )
            session.add(trace)
            session.commit()
            session.refresh(trace)
            return trace
