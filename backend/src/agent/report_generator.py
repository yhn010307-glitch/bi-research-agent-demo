"""GPT Researcher 3582a684 whole-report boundary with product citation/SSE adapters."""
from __future__ import annotations
import asyncio
from src.agent.citation_registry import finalize_report, finalize_registry_report, validate_registry_citations, used_context_ids
from src.agent.gpt_report_prompt import generate_report_prompt, DEFAULT_AGENT_ROLE
from src.agent.gpt_native_prompts import Tone
from src.agent.report_structure import project_report_outline
from src.agent.gpt_report_generation import generate_report
from src.agent.report_streaming import report_generation_events

def _report_source(state, literatures, *, search_scope=None):
    sources = ([row["literature"] for row in state.reference_registry] if state is not None
               else [vars(literature) for literature in literatures])
    kinds = {"local" if source.get("evidence_id") or source.get("source_type") == "rag" else "web"
             for source in sources}
    fallback = "local" if search_scope == "bi_only" else "web"
    return "hybrid" if len(kinds) > 1 else next(iter(kinds), fallback)

class ReportGenerator:
    def __init__(self, researcher):
        self.researcher = researcher

    def write_report(self, topic, intent, outline, extractions, literatures, *, custom_prompt=""):
        events = self.events(topic, intent, outline, extractions, literatures, custom_prompt=custom_prompt)
        try:
            while True:
                try:
                    next(events)
                except StopIteration as finished:
                    return finished.value
        finally:
            events.close()

    def events(self, topic, intent, outline, extractions, literatures, *, custom_prompt=""):
        agent = self.researcher
        state = getattr(agent, "evidence_session", None)
        context = getattr(agent, "context", "")
        if not str(context or "").strip():
            failures = [r for r in getattr(agent, "_source_statuses", []) if r["status"] in {"error", "unavailable"}]
            if failures:
                raise RuntimeError("未获取可用原文：来源检索或上下文处理失败")
            return f"# {topic}\n\n本次未获取可用来源材料，证据不足，未生成研究结论。"
        role = getattr(agent.config, "agent_role", None) or getattr(agent, "role", None)
        tone = getattr(agent, "tone", None)
        tone = tone if isinstance(tone, Tone) else Tone.Objective
        # Standard GPT reports are written from context, without a draft outline
        # prerequisite (skills/writer.py::write_report). Chapters are a display
        # projection of the completed report, not an additional model contract.
        outline.sections = []
        if state is not None:
            state.section_runs = []
        yield {"type": "status", "message": "正在撰写完整研究报告..."}
        try:
            def generate():
                return asyncio.run(generate_report(query=topic, context=context,
                    agent_role_prompt=role, report_type="research_report", tone=tone,
                    report_source=_report_source(state, literatures,
                        search_scope=getattr(agent.config, "search_scope", None)), websocket=None,
                    cfg=agent.config, custom_prompt=custom_prompt, _bi_researcher=agent))
            writing = report_generation_events(agent, generate)
            try:
                report = yield from writing
            finally:
                writing.close()
            agent._raw_report = report
            if not isinstance(report, str) or not report.strip():
                raise ValueError("模型未返回报告正文")
            if state is not None and getattr(state, "schema_version", 1) != 3:
                report = finalize_registry_report(report, state.reference_registry)
                if not validate_registry_citations(report, state.reference_registry):
                    raise ValueError("报告没有引用本次提供的来源")
            project_report_outline(report, outline)
            if state is not None:
                state.section_runs = [{"section_id": s.id, "title": s.title, "status": "completed", "error": "",
                                       "provided_numbers": [r["number"] for r in state.reference_registry]}
                                      for s in outline.sections]
                state.raw_answer = agent._raw_report
                if getattr(state, "schema_version", 1) == 3:
                    state.set_answer(report)
                else:
                    state.answer = report
                    state.used_context_ids = used_context_ids(report, state.reference_registry)
        except Exception as exc:
            for section in outline.sections:
                section.status = "failed"
            if state is not None:
                for run in state.section_runs:
                    run.update(status="failed", error=str(exc))
            raise
        for section in outline.sections:
            yield {"type": "section_status", "section_id": section.id, "title": section.title, "status": "completed"}
        return report
