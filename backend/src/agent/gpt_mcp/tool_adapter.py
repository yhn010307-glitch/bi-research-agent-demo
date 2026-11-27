"""Expose existing BI business tools to the unchanged GPT MCP executor.

LangChain StructuredTool supplies schema validation/invoke, as expected by
MCPResearchSkill. Original evidence is kept beside native title/href/body;
this module does not rank, summarize, select tools or implement retries.
"""
from __future__ import annotations

import copy
from functools import partial
import time
import uuid

from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from src.services.rag_client import RetrievalStatus, TaskType


class QueryInput(BaseModel):
    query: str


class PageInput(BaseModel):
    url: str


class BusinessToolAdapter:
    """Request-local tool objects, original outputs and execution observations."""

    def __init__(self, researcher, *, record=None, web_search=None, rag_search=None, page_fetcher=None):
        from src.services import search

        self.researcher = researcher
        self.record = record or _record
        self.observations = []
        self.source_records = []
        cfg = researcher.config
        self._web_search = web_search or researcher._search_web
        # Reuse the public service directly: the legacy _search_rag method
        # wraps it in an additional retry loop that MCPResearchSkill lacks.
        self._rag_search = rag_search or search.search_rag
        self._page_fetcher = page_fetcher or partial(search.fetch_web_page, user_agent=cfg.user_agent)
        self.tools = []
        if cfg.enable_web:
            self.tools.extend([
                StructuredTool.from_function(self.search_web, name="search_web",
                    description=search.search_web.__doc__, args_schema=QueryInput),
                StructuredTool.from_function(self.read_web_page, name="read_web_page",
                    description=search.fetch_web_page.__doc__, args_schema=PageInput),
            ])
        if cfg.enable_rag and cfg.search_scope != "web_only":
            self.tools.append(StructuredTool.from_function(self.search_documents, name="search_documents",
                description=search.search_rag.__doc__, args_schema=QueryInput))

    def _run(self, name, arguments, operation, convert):
        owner = self.researcher
        owner._ensure_db_init()
        owner._ensure_usage_session()
        started, call_id = time.perf_counter(), uuid.uuid4().hex
        raw, status, error, sources, items = None, "error", None, [], []
        try:
            raw = operation()
            status, items, sources = convert(raw)
            if status not in ("ok", "no_evidence"):
                message = (raw.get("error") or raw.get("message")) if isinstance(raw, dict) else raw.message
                raise RuntimeError(message or f"{name}: {status}")
            for index, (item, original) in enumerate(zip(items, sources)):
                self.source_records.append({"logical_call_id": call_id, "item_index": index,
                    "tool_name": name, "native_result": copy.deepcopy(item), "original": copy.deepcopy(original)})
            return items
        except BaseException as exc:
            error = exc
            if status in ("ok", "no_evidence"):
                status = "error"
            raise
        finally:
            serialized = raw.to_dict() if hasattr(raw, "to_dict") else copy.deepcopy(raw)
            observation = {"tool_name": name, "logical_call_id": call_id,
                "arguments": dict(arguments), "status": status, "success": error is None,
                "raw_result": serialized,
                "error": f"{type(error).__name__}: {error}" if error is not None else None,
                "duration_ms": max(0, int((time.perf_counter() - started) * 1000)),
                "internal_transport_attempts": None}
            self.observations.append(observation)
            self.record(session_id=owner.session_id,
                tool_name={"search_web": "web", "search_documents": "rag", "read_web_page": "web_page"}[name],
                tool_params=arguments,
                tool_result={"status": status, "count": len(items), "raw_result": serialized,
                             "internal_transport_attempts": None},
                success=error is None, error_message=observation["error"], duration_ms=observation["duration_ms"],
                logical_call_id=call_id, attempt_number=1)

    def search_web(self, query: str):
        return self._run("search_web", {"query": query},
            lambda: self._web_search(query, self.researcher.config.max_search_results_per_query), self._web_result)

    @staticmethod
    def _web_result(raw):
        if not isinstance(raw, dict) or not isinstance(raw.get("results"), list):
            raise ValueError("Web tool returned an invalid result contract")
        status = raw.get("status", "ok" if raw["results"] else "no_evidence")
        if status not in ("ok", "no_evidence"):
            return status, [], []
        items = [{"title": row.get("title", ""), "href": row.get("url") or row.get("href", ""),
                  "body": row.get("raw_content", "") if row.get("requires_scraping") is False
                          else row.get("snippet", "")} for row in raw["results"]]
        return status, items, raw["results"]

    def search_documents(self, query: str):
        return self._run("search_documents", {"query": query},
            lambda: self._rag_search(query, top_k=self.researcher.config.rag_top_k,
                                    task_type=TaskType.EVIDENCE_LOOKUP), self._rag_result)

    @staticmethod
    def _rag_result(raw):
        if raw.status is not RetrievalStatus.OK:
            return raw.status.value, [], []
        items, sources = [], []
        for evidence in raw.results:
            citation = evidence.citation
            items.append({"title": citation.title,
                "href": citation.pdf_path or f"evidence://{citation.evidence_id}", "body": evidence.content})
            sources.append({**evidence.to_dict(), "corpus_version": raw.corpus_version,
                            "citation": citation.format(), "source_type": "rag"})
        return raw.status.value, items, sources

    def read_web_page(self, url: str):
        return self._run("read_web_page", {"url": url}, lambda: self._page_fetcher(url), self._page_result)

    @staticmethod
    def _page_result(raw):
        if not isinstance(raw, dict) or "status" not in raw:
            raise ValueError("Page tool returned an invalid result contract")
        status = raw["status"]
        if status != "ok":
            return status, [], []
        if not isinstance(raw.get("raw_content"), str) or not raw["raw_content"].strip():
            raise ValueError("Page tool returned ok without the required source text")
        return status, [{"title": raw.get("title", ""), "href": raw["url"], "body": raw["raw_content"]}], [raw]


def _record(**kwargs):
    from src.db.database import create_tool_call
    return create_tool_call(**kwargs)
