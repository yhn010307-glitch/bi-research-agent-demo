"""Request-local BI wiring for GPT's cached fast MCP path, not a new planner.

Pinned references: MCPRetriever.search_async (select -> execute -> max_results)
and skills/researcher.py (_get_context_by_web_search's fast cache and original
context combiner). SQLite working memory is a BI provenance interface.
"""
from __future__ import annotations

import copy
from dataclasses import fields
import json
import logging

from src.db import database as db
from src.db.models import Literature
from .context import NativeContext
from .dependencies import bind_dependencies
from .model_adapter import ResearchModelAdapter
from .research import MCPResearchSkill
from .tool_adapter import BusinessToolAdapter
from .tool_selector import MCPToolSelector

CATEGORY = "gpt_tool_research"


class _ObservedSelector(MCPToolSelector):
    used_fallback = False

    def _fallback_tool_selection(self, all_tools, max_tools):
        self.used_fallback = True
        return super()._fallback_tool_selection(all_tools, max_tools)


def combine_context(entries, web_context, query):
    native = NativeContext()
    native.logger = logging.getLogger(__name__)
    return native._combine_mcp_and_web_context(entries, web_context, query)


def save_archive(agent, archive):
    content = json.dumps(archive, ensure_ascii=False, allow_nan=False)
    existing = db.get_working_memories(agent.session_id, category=CATEGORY)
    if existing:
        db.update_working_memory(existing[0].memory_id, content=content)
    else:
        db.create_working_memory(f"{agent.session_id}:gpt-tools", agent.session_id, CATEGORY, content)


def load_archive(session_id):
    rows = db.get_working_memories(session_id, category=CATEGORY)
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("工具研究存档不唯一")
    value = json.loads(rows[0].content)
    if (not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1
            or not isinstance(value.get("research_context"), str)
            or not isinstance(value.get("context_entries"), list)):
        raise ValueError("工具研究存档结构损坏")
    return value


async def run_tool_research(agent, query):
    tools = BusinessToolAdapter(agent)
    selector = _ObservedSelector(agent.config)
    rows, selector_calls = [], []
    selected, results = [], []
    archive = {"version": 1, "query": query, "strategy": "fast", "status": "running",
        "available_tools": [t.name for t in tools.tools], "selected_tools": [],
        "selector_calls": selector_calls, "used_fallback": False, "model_calls": rows,
        "tool_observations": tools.observations, "source_records": tools.source_records,
        "results": results, "context_entries": [], "research_context": "", "undispatched_calls": [],
        "setup_errors": []}

    def record(**row):
        rows.append(copy.deepcopy(row))
        return db.create_tool_call(**row)

    model = ResearchModelAdapter(agent, record=record)

    async def completion(**kwargs):
        try:
            text = await model.completion(**kwargs)
        except BaseException as exc:
            selector_calls.append({"success": False, "error_type": type(exc).__name__, "error": str(exc)})
            raise
        selector_calls.append({"success": bool(text), "response": text})
        return text

    def provider_factory(*args, **kwargs):
        try:
            return model.provider_factory(*args, **kwargs)
        except Exception as exc:
            archive["setup_errors"].append({"error_type": type(exc).__name__, "error": str(exc)})
            raise

    try:
        with bind_dependencies(completion=completion, provider_factory=provider_factory):
            selected = await selector.select_relevant_tools(query, tools.tools, max_tools=3)
            results = await MCPResearchSkill(agent.config).conduct_research_with_tools(query, selected)
            # MCPRetriever.search_async defaults to max_results=10.
            results = results[:10]
        archive["selected_tools"] = [t.name for t in selected]
        archive["results"] = results
        # Same fields as native _execute_mcp_research_for_queries.
        archive["context_entries"] = [{"content": r.get("body", ""), "url": r.get("href", ""),
            "title": r.get("title", ""), "query": query, "source_type": "mcp"}
            for r in results if r.get("body")]
        # Observe issued-but-not-executed calls without inflating actual tools.
        pending = list(tools.observations)
        declared_args = {tool.name: set(tool.args) for tool in tools.tools}
        for row in rows:
            for call in (row.get("tool_result") or {}).get("tool_calls", []):
                # Native execution uses this call's name AND args. Compare
                # the schema's actual arguments; StructuredTool ignores extra
                # fields, so raw JSON equality would invent false failures.
                arguments = {k: v for k, v in call["args"].items()
                             if k in declared_args.get(call["name"], ())}
                index = next((i for i, obs in enumerate(pending)
                    if obs["tool_name"] == call["name"] and obs["arguments"] == arguments), None)
                if index is None:
                    archive["undispatched_calls"].append(copy.deepcopy(call))
                else:
                    pending.pop(index)
        failed = (bool(archive["setup_errors"]) or any(not c["success"] for c in selector_calls)
            or any(not row["success"] or (row.get("tool_result") or {}).get("invalid_tool_calls") for row in rows)
            or any(not obs["success"] for obs in tools.observations) or bool(archive["undispatched_calls"]))
        archive["status"] = ("partial" if results else "failed") if failed else ("completed" if results else "no_evidence")
        return archive
    except BaseException as exc:
        archive.update(status="failed", error_type=type(exc).__name__, error=str(exc))
        raise
    finally:
        archive["used_fallback"] = selector.used_fallback
        try:
            await model.aclose()
        finally:
            save_archive(agent, archive)


def add_original_sources(state, archive):
    """Attach actual original evidence only; raw native context stays intact."""
    pending = copy.deepcopy(archive["source_records"])
    allowed = {f.name for f in fields(Literature)}
    for result in archive["results"]:
        index = next((i for i, record in enumerate(pending) if record["native_result"] == result), None)
        if index is None:
            continue  # e.g. mcp://llm_analysis is not a retrieved original.
        record = pending.pop(index)
        raw = record["original"]
        rag = record["tool_name"] == "search_documents"
        body = raw.get("content") if rag else raw.get("raw_content")
        if not body or (not rag and (raw.get("requires_scraping") is not False or raw.get("status", "ok") != "ok")):
            continue  # A web preview stays in MCP context, never an original.
        page = {**raw, "raw_content": body, "url": result["href"], "requires_scraping": False,
                "source_type": "rag" if rag else raw.get("source_type", "web")}
        metadata = {k: copy.deepcopy(v) for k, v in raw.items() if k in allowed}
        metadata.update(id=raw.get("evidence_id") or result["href"], title=raw.get("title", result["title"]),
            url=result["href"], raw_content=body, abstract=body,
            source_type=page["source_type"],
            author=", ".join(raw["authors"]) if raw.get("authors") else raw.get("author"),
            year=str(raw["year"]) if raw.get("year") is not None else None)
        if rag:
            metadata["evidence_citation"] = raw["citation"]
        state.add_pages(archive["query"], [page], [Literature(**metadata)])
