"""GPT Researcher 3582a684: query-selected originals, with product persistence."""
from __future__ import annotations
import asyncio
import json
import time
from src.agent.context_manager import ContextManager
from src.agent.research_state import ResearchState, config_fingerprint
from src.db import database
from src.db.models import Literature, TodoItem
from src.services.rag_client import TaskType
from src.agent.gpt_native_prompts import PromptFamily
from src.agent.gpt_source_observer import native_source_identifier
from langchain_core.documents import Document

def format_evidence_context(contexts, registry, *, schema_version=3):
    if schema_version == 3:
        return PromptFamily.pretty_print_docs([Document(page_content=context.context,
            metadata={"source": native_source_identifier(context.page),
                      "title": context.page.get("title", "")}) for context in contexts])
    # Historical archives keep their original stable-number display contract.
    numbers = {cid: row["number"] for row in registry for cid in row["context_ids"]}
    return "\n\n".join(f"[{numbers[c.id]}] {c.text.doc.citation}\nContext ID: {c.id}\n"
        f"Question: {c.question}\nOriginal excerpt:\n{c.context}" for c in contexts)

class ResearchConductor:
    def __init__(self, researcher):
        self.researcher = researcher

    def conduct_research(self, topic, intent):
        agent = self.researcher
        agent.context_manager = ContextManager(agent.config)
        agent.context, agent._raw_report = "", ""
        agent._search_cache, agent._web_search_cache = {}, {}
        agent._source_statuses = []
        state = ResearchState(topic, config_fingerprint(agent.config))
        agent.evidence_session = state
        # GPT 3582a684 skills/researcher.py::conduct_research/_get_context_by_urls:
        # specified sources precede ordinary search and skip query planning.
        # complement_source_urls defaults to False; this product exposes only
        # that default, with no silent fallback to Web/RAG on empty material.
        if getattr(agent, "source_urls", []):
            yield {"type": "status", "message": "正在读取指定来源..."}
            urls = list(dict.fromkeys(agent.source_urls))
            web = {"query": topic, "backend": "source_urls", "status": "ok",
                   "results": [{"url": url, "title": "", "source": "source_urls",
                                "source_type": "web", "requires_scraping": True} for url in urls]}
            started = time.perf_counter()
            try:
                literatures = agent._accept_sources(None, web)
                agent.context_manager.get_context(topic)
                state.add_pages(topic, agent.context_manager.get_selected_pages(), literatures)
            except Exception as exc:
                database.create_tool_call(session_id=agent.session_id, tool_name="source_urls",
                    tool_params={"urls": urls}, success=False, error_message=str(exc),
                    duration_ms=max(0, int((time.perf_counter() - started) * 1000)))
                raise
            database.create_tool_call(session_id=agent.session_id, tool_name="source_urls",
                tool_params={"urls": urls}, tool_result={"count": len(state.contexts),
                    "content_statuses": [page.get("fetch_status") for page in web["results"]]}, success=True,
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)))
            agent.context = format_evidence_context(state.contexts, state.reference_registry)
            if not agent.context:
                yield {"type": "status", "message": "指定来源中未找到相关上下文"}
            return [], state.contexts, [Literature(**r["literature"]) for r in state.reference_registry]
        tool_archive = None
        if agent.config.mcp_strategy == "fast":
            from src.agent.gpt_mcp.runtime import run_tool_research, add_original_sources, save_archive
            yield {"type": "status", "message": "正在使用GPT工具选择与执行接口研究原始问题..."}
            # GPT's fast path populates a cache before initial search/planning.
            # Existing direct retrieval remains available alongside MCP tools.
            tool_archive = asyncio.run(run_tool_research(agent, topic))
            agent._mcp_archive = tool_archive
            try:
                add_original_sources(state, tool_archive)
            except Exception as exc:
                tool_archive.update(status="failed", error_type=type(exc).__name__, error=str(exc))
                save_archive(agent, tool_archive)
                raise
            if tool_archive["status"] in {"failed", "partial"}:
                state.failures.append({"query": topic, "stage": "gpt_tools",
                    "error_type": tool_archive.get("error_type", "ToolResearchFailure")})
                agent._source_statuses.append({"tool": "gpt_tools", "query": topic,
                    "status": "error", "error": tool_archive.get("error", "工具步骤含失败；详见工具研究记录")})
            yield {"type": "tool_research", "status": tool_archive["status"],
                   "selected_tools": tool_archive["selected_tools"],
                   "used_fallback": tool_archive["used_fallback"],
                   "tool_calls": len(tool_archive["tool_observations"])}
            yield {"type": "status", "message": "工具步骤已记录，后续子问题复用本次结果，不重复选择工具。"}
        yield {"type": "status", "message": "正在获取规划所需的初搜资料..."}
        # GPT plans queries over provided source material. BI's public corpus
        # API supplies raw passages through one fixed data-access adapter;
        # task titles and generated intent do not select another index.
        initial = agent._retrieve_sources(topic, TaskType.EVIDENCE_LOOKUP)
        todos = agent._plan_todos(topic, intent, search_results=initial)
        # GPT skills/researcher.py appends the original query for every ordinary
        # research report, even when the generated query list already has it.
        todos.append(TodoItem(id=len(todos)+1, title=topic, intent="原始问题", query=topic))
        yield {"type": "todo_list", "tasks": [agent._serialize_todo(t) for t in todos]}
        research_contexts = []
        try:
            literatures = agent._accept_sources(*initial)
            agent.context_manager.get_context(topic)
            initial_contexts = state.add_pages(topic, agent.context_manager.get_selected_pages(), literatures)
            if tool_archive is not None:
                research_contexts.append(format_evidence_context(initial_contexts, state.reference_registry))
        except Exception as exc:
            state.failures.append({"query": topic, "stage": "context", "error_type": type(exc).__name__})
            agent._source_statuses.append({"tool": "context", "query": topic, "status": "error", "error": str(exc)})
        for task in todos:
            row = database.create_task(agent.session_id, task.title, task.intent, task.query)
            task.status = "executing"
            database.update_task_status(row.id, task.status)
            yield {"type": "task_status", "task_id": task.id, "title": task.title, "status": task.status}
            try:
                rag, web = agent._retrieve_sources(task.query, TaskType.EVIDENCE_LOOKUP)
                literatures = agent._accept_sources(rag, web)
                task.literatures = literatures
                manager = ContextManager(agent.config)
                manager.add_search_results(rag, agent._prepared_web(web))
                manager.get_context(task.query)
                contexts = state.add_pages(task.query, manager.get_selected_pages(), literatures)
                task.evidence_context_ids = [c.id for c in contexts]
                statuses = []
                if rag is not None:
                    statuses.append({"tool": "rag", "query": task.query, "status": rag.status.value, "error_code": rag.error_code})
                if web is not None:
                    statuses.append({"tool": "web", "query": task.query, "status": web["status"],
                        "content_statuses": [r.get("fetch_status") for r in web["results"]]})
                statuses.append({"tool": "context", "context_ids": task.evidence_context_ids, "strategy": "gpt_original_context"})
                task.sources_summary = json.dumps(statuses, ensure_ascii=False)
                task.summary = format_evidence_context(contexts, state.reference_registry) or "没有相关来源材料"
                if tool_archive is not None:
                    from src.agent.gpt_mcp.runtime import combine_context
                    task.summary = combine_context(tool_archive["context_entries"],
                        format_evidence_context(contexts, state.reference_registry), task.query)
                    research_contexts.append(task.summary)
                task.status = "completed"
                database.update_task_status(row.id, task.status, task.summary, task.sources_summary)
                yield {"type": "task_status", "task_id": task.id, "title": task.title, "status": task.status,
                    "intent": task.intent, "summary": task.summary, "evidence": [c.to_dict() for c in contexts]}
            except Exception as exc:
                task.status = "failed"
                state.failures.append({"query": task.query, "stage": "context", "error_type": type(exc).__name__})
                agent._source_statuses.append({"tool": "context", "query": task.query, "status": "error", "error": str(exc)})
                database.update_task_status(row.id, "failed", summary=str(exc), sources_summary=task.sources_summary)
                yield {"type": "task_status", "task_id": task.id, "title": task.title, "status": "failed", "error": str(exc)}
        agent.context_manager.merge_selected_pages([c.page for c in state.contexts])
        agent.context = format_evidence_context(state.contexts, state.reference_registry)
        if tool_archive is not None:
            # Native _get_context_by_web_search joins initial + per-query
            # contexts; the native combiner, not a BI prompt, adds cached MCP.
            agent.context = " ".join(context for context in research_contexts if context)
            tool_archive["research_context"] = agent.context
            tool_archive["original_context_ids"] = list(state.selected_context_ids)
            save_archive(agent, tool_archive)
        return todos, state.contexts, [Literature(**r["literature"]) for r in state.reference_registry]
