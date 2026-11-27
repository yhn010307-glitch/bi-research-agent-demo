"""Historical offline writer (never dispatched by the live runtime). Writing boundary from GPT Researcher skills/writer.py::write_report.

Source: 3582a6841fe7dc801e2a34e34ee408641aea9bce, Apache-2.0.
Numeric references adapt the upstream source-only citation rule to existing UI.
"""
from __future__ import annotations

from src.agent.citation_registry import (finalize_report, validate_citations,
    finalize_registry_report, validate_registry_citations)
from src.agent.legacy_report_prompt import report_generation_prompt
from src.db.models import Literature
from src.agent.storm_sections import (select_section_contexts, section_materials,
    clean_section, validate_section_report)


class ReportGenerator:
    def __init__(self, researcher):
        self.researcher = researcher

    def write_report(self, topic, intent, outline, extractions, literatures):
        events = self.events(topic, intent, outline, extractions, literatures)
        try:
            while True:
                try:
                    next(events)
                except StopIteration as finished:
                    return finished.value
        finally:
            events.close()

    def events(self, topic, intent, outline, extractions, literatures):
        agent = self.researcher
        context = getattr(agent, "context", "")
        if not context.strip():
            state = getattr(agent, "evidence_session", None)
            # PaperQA can legitimately select nothing after scoring originals.
            # GPT's isolated source failures must not override that result.
            if state and (state.contexts or state.rejected_contexts):
                return f"# {topic}\n\n本次未获取可用来源材料，证据不足，未生成研究结论。"
            statuses = getattr(agent, "_source_statuses", [])
            failed = [entry for entry in statuses if entry["status"] in {"error", "unavailable"}]
            if statuses and len(failed) == len(statuses):
                raise RuntimeError("全部资料来源检索失败，无法生成有依据的报告")
            if any(entry["tool"] == "web_content" for entry in failed):
                raise RuntimeError("未获取可用原文：来源正文抓取失败，无法生成有依据的报告")
            if any(entry["tool"] == "context" for entry in failed):
                raise RuntimeError("未获取可用上下文：来源材料处理失败，无法生成有依据的报告")
            if state and state.failures and not state.contexts and not state.rejected_contexts:
                raise RuntimeError("全部证据摘要处理失败，无法生成有依据的报告")
            return f"# {topic}\n\n本次未获取可用来源材料，证据不足，未生成研究结论。"
        state = getattr(agent, "evidence_session", None)
        if state is not None:
            return (yield from self._write_sections(topic, intent, outline, extractions, state))
        # Compatibility for direct callers predating the evidence session.
        summaries = "\n\n".join(
            f"证据 {index}:\n问题: {item.question}\n摘要: {item.context}\n相关性: {item.score}/10\nContext ID: {item.id}"
            for index, item in enumerate(extractions, 1))
        references = "\n".join(f"[{index}] {lit.to_reference_string()}"
                                 for index, lit in enumerate(literatures, 1))
        prompt = report_generation_prompt.format(
            topic=topic, intent_analysis=f"实体: {', '.join(intent.entities)}",
            chapter_contents="\n".join(f"## {s.title}\n{s.description or ''}" for s in outline.sections),
            context=context, extractions=summaries, literatures=references)
        report, _ = agent._call_llm(prompt)
        agent._raw_report = report
        # References come from retrieved metadata, not the model's reconstruction.
        return finalize_report(report, literatures)

    def _write_sections(self, topic, intent, outline, contexts, state):
        agent, registry = self.researcher, state.reference_registry
        if not outline.sections:
            raise ValueError("有证据时必须先生成非空章节大纲")
        titles = [s.title for s in outline.sections]
        if len(set(titles)) != len(titles):
            raise ValueError("章节标题不能重复")
        state.section_runs = [{"section_id": section.id, "title": section.title,
            "query": section.title + " " + (section.description or ""), "status": "pending",
            "provided_context_ids": [], "provided_numbers": [], "omitted_context_ids": [],
            "prompt": "", "raw_response": "", "content": "", "used_context_ids": [], "error": ""}
            for section in outline.sections]
        number_by_id = {cid: row["number"] for row in registry for cid in row["context_ids"]}
        drafts = []
        for section, run in zip(outline.sections, state.section_runs):
            section.status = run["status"] = "generating"
            yield {"type": "section_status", "section_id": section.id, "title": section.title,
                   "status": section.status}
            try:
                candidates = select_section_contexts(section, contexts, agent.config)
                material, provided, omitted = section_materials(candidates, registry, agent.config.context_max_chars)
                run["provided_context_ids"], run["omitted_context_ids"] = provided, omitted
                run["provided_numbers"] = sorted({number_by_id[cid] for cid in provided})
                if not provided:
                    run["status"] = section.status = "insufficient"
                    run["content"] = section.content = f"## {section.title}\n\n本章证据不足，无法形成研究结论。"
                    yield {"type": "section_status", "section_id": section.id, "title": section.title,
                           "status": section.status}
                    continue
                references = "\n".join(f"[{row['number']}] " +
                    Literature(**row["literature"]).to_reference_string()
                    for row in registry if row["number"] in run["provided_numbers"])
                prompt = report_generation_prompt.format(topic=topic,
                    intent_analysis=f"实体: {', '.join(intent.entities)}\n本次只写章节：{section.title}\n"
                        "只输出本章正文；标题由程序添加。子标题从 ### 开始。不得写其他章节。",
                    chapter_contents=f"## {section.title}\n{section.description or ''}",
                    context=material, extractions="原文和问题相关摘要均已按来源编号列在上方。",
                    literatures=references)
                run["prompt"] = prompt
                response, _ = agent._call_llm(prompt)
                run["raw_response"] = response
                drafts.append(response)
                agent._raw_report = drafts[0] if len(drafts) == 1 else "\n\n".join(drafts)
                content = clean_section(response, section.title, outline.title)
                used = validate_registry_citations(content, registry, run["provided_numbers"])
                if not used:
                    raise ValueError("章节没有引用本次提供的来源")
                run["content"] = section.content = content
                run["used_context_ids"] = [cid for cid in provided if number_by_id[cid] in used]
                run["status"] = section.status = "completed"
            except Exception as exc:
                run["status"] = section.status = "failed"
                run["error"] = str(exc) or type(exc).__name__
                run["content"] = section.content = f"## {section.title}\n\n本章生成失败，未形成可用结论。"
            yield {"type": "section_status", "section_id": section.id, "title": section.title,
                   "status": section.status, "error": run["error"]}
        if all(run["status"] == "failed" for run in state.section_runs):
            raise ValueError("全部章节生成失败：" + "; ".join(run["error"] for run in state.section_runs))
        report = f"# {outline.title}\n\n" + "\n\n".join(run["content"] for run in state.section_runs)
        validate_section_report(report, state.section_runs, registry)
        return finalize_registry_report(report, registry)
