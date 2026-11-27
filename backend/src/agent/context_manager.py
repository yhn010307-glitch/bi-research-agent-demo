"""Pinned GPT context selection with BI material/provenance adapters.

The native keyword/none selector controls all passage selection. BI source
metadata is retained in a sidecar; the deprecated total-character budget is
not applied. Source fetching and product context presentation remain separate.
"""

from __future__ import annotations

import asyncio
import copy
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import SimpleNamespace
from typing import Any, Callable

from src.agent.config import DEFAULT_USER_AGENT
from src.agent.gpt_context_adapter import RecordingPromptFamily
from src.agent.gpt_context_lexical import bm25_scores, tokenize
from src.agent.gpt_context_select import select_context as native_select_context
from src.services.rag_client import RetrievalResponse, RetrievalStatus
from src.services.search import fetch_web_page


def _source_key(page: dict[str, Any]) -> tuple[str, ...]:
    if page.get("evidence_id"):
        return ("rag", str(page.get("corpus_version") or ""), str(page["evidence_id"]))
    return ("web", str(page.get("url") or ""))


def _format_page(page: dict[str, Any]) -> str:
    """Format each selected passage with its own source, as pretty_print_docs does."""
    lines = [f"Title: {page.get('title') or 'Untitled'}"]
    if page.get("evidence_id"):
        lines.extend([
            f"Source: {page.get('citation') or page['evidence_id']}",
            f"Evidence ID: {page['evidence_id']}",
            f"Corpus version: {page.get('corpus_version') or 'unknown'}",
        ])
    else:
        lines.append(f"Source: {page.get('url') or ''}")
    lines.append(f"Content kind: {page.get('content_kind', 'webpage')}")
    lines.append(f"Content: {page['raw_content']}")
    return "\n".join(lines)


def select_context(
    query: str,
    pages: list[dict[str, Any]],
    *,
    max_results: int = 10,
    max_chars: int | None = None,
    context_filter: str = "keyword",
    selected_pages: list[dict[str, Any]] | None = None,
) -> str:
    """Run pinned GPT keyword/none selection and retain exact source sidecars.

    ``max_chars`` is accepted only for old chat/revision call compatibility.
    It is deprecated and has no effect: native per-source conversion and
    native selection limits are the only limits applied here.
    """
    if context_filter not in {"keyword", "none"}:
        raise ValueError("Supported context filters: keyword, none; auto/jev/embeddings are outside scope")
    if max_chars is not None:
        warnings.warn(
            "max_chars is deprecated and ignored; pinned GPT context selection has no total-character budget",
            DeprecationWarning,
            stacklevel=2,
        )
    source_pages = copy.deepcopy(pages)
    recorder = RecordingPromptFamily(source_pages)

    async def select():
        return await native_select_context(
            query,
            source_pages,
            SimpleNamespace(context_filter=context_filter),
            max_results=max_results,
            prompt_family=recorder,
        )

    def run():
        return asyncio.run(select())

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        context = run()
    else:
        # Chat can request report context from an existing event loop. The
        # coroutine owns its loop in a worker; no nested asyncio.run is used.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpt-context") as worker:
            context = worker.submit(run).result()
    if selected_pages is not None:
        selected_pages.extend(copy.deepcopy(recorder.selected_pages))
    return context


class ContextManager:
    """Per-research material store; creating one never loads models or indices."""

    def __init__(self, cfg: Any = None, page_fetcher: Callable[..., dict] | None = None,
                 *, max_chars: int | None = None):
        self.cfg = cfg
        # Retain this field for callers reading historical configuration; it
        # never limits native keyword/none selection.
        self.max_chars = getattr(cfg, "context_max_chars", 24000) if max_chars is None else max_chars
        if max_chars is not None:
            warnings.warn(
                "ContextManager.max_chars is deprecated and ignored by pinned GPT context selection",
                DeprecationWarning,
                stacklevel=2,
            )
        # actions/web_scraping.py -> Scraper.__init__ passes cfg.user_agent
        # through to HTTP. Explicitly injected fetchers keep their URL-only API.
        self._page_fetcher = page_fetcher or partial(
            fetch_web_page, user_agent=getattr(cfg, "user_agent", DEFAULT_USER_AGENT))
        self._pages: dict[tuple[str, ...], dict[str, Any]] = {}
        self._web_cache: dict[str, dict[str, Any]] = {}
        self.tool_statuses: list[dict[str, Any]] = []
        self._selected_pages: list[dict[str, Any]] = []

    def prepare_web_results(self, response: dict[str, Any] | None) -> dict[str, Any]:
        """Read planning URLs once; a search preview never becomes page text.

        Explicit requires_scraping=False + raw_content is the prefetched
        contract from upstream. No length heuristic is needed because all
        supported BI_Agent search adapters declare that contract.
        """
        prepared = copy.deepcopy(response or {"results": [], "status": "no_evidence"})
        results = prepared.get("results") or []
        output = []
        for item in results:
            if not isinstance(item, dict):
                continue
            result = dict(item)
            fetch_mode, fetch_duration_ms = "missing_url", None
            url = str(result.get("url") or result.get("href") or "").strip()
            result["url"] = url
            if url and result.get("requires_scraping") is False and result.get("raw_content"):
                fetch_mode = "prefetched"
                result.update(full_content=True, content_kind=result.get("content_kind") or "webpage",
                              fetch_status="ok")
                if url:
                    self._web_cache[url] = dict(result)
            elif url:
                fetch_mode = "cache"
                if url not in self._web_cache:
                    fetch_mode = "fetch"
                    started = time.perf_counter()
                    try:
                        self._web_cache[url] = self._page_fetcher(url)
                    except Exception as exc:
                        self._web_cache[url] = {"url": url, "status": "error", "error": str(exc)}
                    fetch_duration_ms = max(0, int((time.perf_counter() - started) * 1000))
                fetched = self._web_cache[url]
                result["fetch_status"] = fetched.get("status", fetched.get("fetch_status", "error"))
                if fetched.get("raw_content") and result["fetch_status"] == "ok":
                    result.update(raw_content=fetched["raw_content"], full_content=True,
                                  requires_scraping=False, content_kind=fetched.get("content_kind", "webpage"))
                    result["title"] = result.get("title") or fetched.get("title") or url
                else:
                    result.update(raw_content="", full_content=False, requires_scraping=True)
                    result["fetch_error"] = fetched.get("error") or fetched.get("message")
            else:
                result.update(raw_content="", full_content=False, fetch_status="no_evidence")
            body = result.get("raw_content")
            result["_fetch_observation"] = {
                "mode": fetch_mode, "duration_ms": fetch_duration_ms,
                "usable_body": result.get("fetch_status") == "ok" and isinstance(body, str) and bool(body.strip()),
                "body_characters": len(body) if isinstance(body, str) else 0,
            }
            output.append(result)
        prepared["results"] = output
        prepared["count"] = len(output)
        return prepared

    def add_search_results(self, rag_results: RetrievalResponse | None = None,
                           web_results: dict[str, Any] | None = None) -> None:
        if rag_results is not None:
            self.tool_statuses.append({"tool": "rag", "status": rag_results.status.value,
                                       "error_code": rag_results.error_code})
            if rag_results.status is RetrievalStatus.OK:
                for evidence in rag_results.results:
                    citation = evidence.citation
                    page = {
                        **evidence.to_dict(), "source_type": "rag", "title": citation.title,
                        "raw_content": evidence.content, "content_kind": "evidence",
                        "corpus_version": rag_results.corpus_version, "citation": citation.format(),
                        "url": citation.pdf_path or f"evidence://{citation.evidence_id}",
                    }
                    self._pages[_source_key(page)] = page
        if web_results is not None:
            self.tool_statuses.append({"tool": "web", "status": web_results.get("status", "ok"),
                                       "error_code": web_results.get("error_code")})
            for result in web_results.get("results", []):
                if result.get("url") and result.get("requires_scraping") is False and result.get("raw_content"):
                    self._pages[_source_key(result)] = dict(result)

    def get_pages(self) -> list[dict[str, Any]]:
        return copy.deepcopy(list(self._pages.values()))

    def get_context(self, query: str, *, max_results: int = 10, max_chars: int | None = None) -> str:
        self._selected_pages = []
        return select_context(query, self.get_pages(), max_results=max_results,
                              max_chars=max_chars,
                              context_filter=getattr(self.cfg, "context_filter", "keyword"),
                              selected_pages=self._selected_pages)

    def get_selected_pages(self) -> list[dict[str, Any]]:
        """Exact selected source identities; callers must not use substring matching."""
        return copy.deepcopy(self._selected_pages)

    def merge_selected_pages(self, pages: list[dict[str, Any]]) -> str:
        """Append query-selected context, following ResearchConductor upstream.

        Each query has already used native selection. Upstream joins these
        contexts without ranking them a second time against the topic.
        Cached BI_Agent retrievals can repeat the same passage, so only exact
        source-and-text duplicates are omitted. No source is re-ranked here.
        """
        unique = {}
        for page in pages:
            if str(page.get("raw_content") or "").strip():
                unique.setdefault((_source_key(page), page["raw_content"]), page)
        self._selected_pages = copy.deepcopy(list(unique.values()))
        return "\n\n".join(_format_page(page) for page in self._selected_pages)

    def get_similar_content_by_query(self, query: str, pages: list[dict]) -> str:
        return select_context(query, pages,
                              context_filter=getattr(self.cfg, "context_filter", "keyword"))
