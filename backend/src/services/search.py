"""Retrieval adapters following GPT Researcher 3582a684 (Apache-2.0).

Upstream references: retrievers/duckduckgo, tavily, bing, exa; scraper/beautiful_soup;
skills/researcher.py's explicit requires_scraping contract. Transport payloads
are adapted to BI_Agent's existing dict interface and four-state RAG contract.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any
from urllib.parse import urlparse

from src.agent.config import DEFAULT_USER_AGENT

from .rag_client import RetrievalRequest, RetrievalResponse, Retriever, TaskType, get_default_rag_client
from .url_security import UnsafeURLError, validate_url

logger = logging.getLogger(__name__)
MAX_CONTENT_BYTES = 10 * 1024 * 1024
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}

# The outer Scraper.extract_data_from_url guards must accompany the
# BeautifulSoup backend. These constants and predicates follow pinned
# gpt_researcher/scraper/scraper.py; HTTP 200 alone is not usable material.
_BLOCK_PAGE_MARKERS = (
    "anubis uses a proof-of-work scheme",
    "making sure you're not a bot",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "researchgate - temporarily unavailable",
    "please verify you are a human",
    "attention required! | cloudflare",
    "sorry, you have been blocked",
)
_BLOCK_PAGE_CHECK_PREFIX_LEN = 5_000
_MIN_LENGTH_FOR_WORDLIST_CHECK = 200_000
_MAX_SENTENCE_DENSITY = 1 / 5000
_SENTENCE_ENDING_CHARS = frozenset(".!?。！？")
_PDF_STRUCTURE_MARKERS = ("endobj", "endstream", "/FlateDecode", "xref", "trailer")
_MIN_PDF_MARKER_HITS = 2


def _looks_like_block_page(text: str) -> bool:
    prefix = text[:_BLOCK_PAGE_CHECK_PREFIX_LEN].lower()
    return any(marker in prefix for marker in _BLOCK_PAGE_MARKERS)


def _looks_like_word_list(text: str) -> bool:
    if len(text) < _MIN_LENGTH_FOR_WORDLIST_CHECK:
        return False
    sentence_endings = sum(1 for ch in text if ch in _SENTENCE_ENDING_CHARS)
    return (sentence_endings / len(text)) < _MAX_SENTENCE_DENSITY


def _looks_like_unextracted_pdf(text: str) -> bool:
    if text.startswith("%PDF-"):
        return True
    hits = sum(1 for marker in _PDF_STRUCTURE_MARKERS if marker in text)
    return hits >= _MIN_PDF_MARKER_HITS


def _web_response(query: str, backend: str, results: list[dict], *,
                  status: str | None = None, error_code: str | None = None,
                  message: str | None = None) -> dict[str, Any]:
    return {"query": query, "backend": backend, "results": results, "count": len(results),
            "status": status or ("ok" if results else "no_evidence"),
            "error_code": error_code, "message": message}


def _normalize_hits(rows: Any, backend: str, max_results: int) -> list[dict[str, Any]]:
    """The upstream retrievers' URL/body normalization; every body is a preview."""
    if not isinstance(rows, list):
        raise ValueError("Search provider results must be a list")
    results = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = row.get("href") or row.get("link") or row.get("url") or ""
        if not url or url in seen:
            continue
        if urlparse(str(url)).scheme not in {"http", "https"}:
            continue
        seen.add(url)
        body = row.get("body") or row.get("content") or row.get("snippet") or row.get("description") or ""
        results.append({"url": url, "title": row.get("title") or row.get("name") or url,
                        "snippet": str(body), "source": backend, "source_type": "web",
                        "requires_scraping": True, "full_content": False})
        if len(results) >= max_results:
            break
    return results


def _search_error_diagnostics(exc: Exception, secret: str | None) -> dict[str, Any]:
    """Retain upstream's str(error), with bounded/redacted BI diagnostics.

    This changes observation only, never classifies an error from its wording
    or adds retries. Unknown HTTP status stays unknown.
    """
    def safe_text(value: Exception) -> str:
        text = str(value)
        if secret:
            text = text.replace(secret, "[REDACTED]")
        text = re.sub(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", r"\1 [REDACTED]", text)
        text = re.sub(
            r'''(?i)\b(authorization|proxy-authorization|api[_-]?key|access[_-]?token|token|password|passwd|secret)\b["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;&}\]]+)''',
            lambda m: m.group(1) + "=[REDACTED]", text)

        def public_host(match):
            try:
                parsed = urlparse(match.group(0))
                return f"{parsed.scheme}://{parsed.hostname}/[URL_DETAILS_REDACTED]"
            except ValueError:
                return "[URL_REDACTED]"

        # Error URLs may contain credentials, signed queries or request text.
        text = re.sub(r'''https?://[^\s'"<>]+''', public_host, text)
        text = re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", text)
        return " ".join(text.split())[:2000]

    chain, seen, current = [], set(), exc
    while current is not None and id(current) not in seen and len(chain) < 3:
        seen.add(id(current))
        response = getattr(current, "response", None)
        status = getattr(current, "status_code", None)
        if status is None and response is not None:
            status = getattr(response, "status_code", None)
        chain.append({"type": type(current).__name__, "module": type(current).__module__,
                      "message": safe_text(current),
                      "http_status": status if type(status) is int and 100 <= status <= 599 else None})
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return {"exceptions": chain, "chain_truncated": current is not None}


def search_web(query: str, max_results: int = 5, timeout: int = 25, *,
               backend: Any = "duckduckgo", api_key: str | None = None) -> dict[str, Any]:
    """Call only the configured retriever; never fabricate successful results.

    Provider transport follows the pinned GPT Researcher adapters. As in
    upstream, Tavily/ddgs return previews and their pages must still be read.
    This adapter keeps errors distinct from a valid empty provider response.
    """
    query = query.strip()
    if not query or max_results <= 0 or timeout <= 0:
        raise ValueError("query must be nonempty and search limits positive")
    provider = str(getattr(backend, "value", backend)).strip().lower()
    if provider not in {"duckduckgo", "tavily", "bing", "exa"}:
        raise ValueError(f"Unsupported web search backend: {provider}")
    key = api_key
    try:
        if provider == "duckduckgo":
            # No runtime pip installation: a missing optional package is a
            # tool-unavailable state, not a reason to mutate the environment.
            try:
                from ddgs import DDGS
                engine_options = {"backend": "duckduckgo"}
            except ImportError:
                from duckduckgo_search import DDGS
                engine_options = {}
            client = DDGS(timeout=timeout)
            rows = list(client.text(query, region="wt-wt", max_results=max_results, **engine_options))
        elif provider == "exa":
            from .gpt_exa import search_exa
            key = api_key if api_key is not None else os.getenv("EXA_API_KEY")
            if not key or not key.strip():
                return _web_response(query, provider, [], status="unavailable",
                                     error_code="SEARCH_KEY_MISSING", message="exa key is not configured")
            rows = search_exa(query, key, max_results=max_results, timeout=timeout)
        else:
            import requests
            key = api_key if api_key is not None else os.getenv(
                "TAVILY_API_KEY" if provider == "tavily" else "BING_API_KEY")
            if not key:
                return _web_response(query, provider, [], status="unavailable",
                                     error_code="SEARCH_KEY_MISSING", message=f"{provider} key is not configured")
            if provider == "tavily":
                # Same site: conversion as upstream TavilySearch.search().
                domains = [value.strip(",").split("/")[0]
                           for value in re.findall(r"site:(\S+)", query, re.IGNORECASE)]
                normalized_query = re.sub(r"site:(\S+)", "", query, flags=re.IGNORECASE).strip()
                response = requests.post("https://api.tavily.com/search", json={
                    "query": normalized_query[:400], "search_depth": "basic", "topic": "general",
                    "max_results": max_results, "api_key": key, "include_raw_content": False,
                    "include_domains": list(dict.fromkeys(domains)) or None,
                }, timeout=timeout)
                # Pinned TavilySearch._search parses only HTTP 200. Preserve
                # BI's explicit error/status contract for other responses.
                if response.status_code == 200:
                    payload = response.json()
                else:
                    response.raise_for_status()
                    raise requests.HTTPError("Tavily returned a non-200 search response", response=response)
                if not isinstance(payload, dict):
                    raise ValueError("Tavily returned a non-object response")
                rows = payload.get("results", [])
            else:
                response = requests.get("https://api.bing.microsoft.com/v7.0/search", headers={
                    "Ocp-Apim-Subscription-Key": key, "Content-Type": "application/json",
                }, params={"responseFilter": "Webpages", "q": query, "count": max_results,
                           "setLang": "en-GB", "textDecorations": False,
                           "textFormat": "HTML", "safeSearch": "Strict"}, timeout=timeout)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ValueError("Bing returned a non-object response")
                rows = payload.get("webPages", {}).get("value", [])
        return _web_response(query, provider, _normalize_hits(rows, provider, max_results))
    except ImportError:
        return _web_response(query, provider, [], status="unavailable", error_code="SEARCH_PACKAGE_MISSING",
                             message="The configured search provider package is unavailable")
    except Exception as exc:
        # Pinned Duckduckgo.search prints str(exc). Keep its diagnostic value
        # without exposing provider credentials or changing the error contract.
        details = _search_error_diagnostics(exc, key)
        logger.warning("Web search failed: backend=%s type=%s details=%s", provider, type(exc).__name__,
                       json.dumps(details, ensure_ascii=False))
        result = _web_response(query, provider, [], status="error", error_code="WEB_SEARCH_FAILED",
                               message=f"{provider} search failed ({type(exc).__name__})")
        result["diagnostics"] = details
        return result


def fetch_web_page(url: str, timeout: float = 10, *, session: Any = None,
                   user_agent: str = DEFAULT_USER_AGENT) -> dict[str, Any]:
    """Read source text through the upstream BeautifulSoup/PDF scraper pattern.

    HTTP failures produce no context. The 10 MiB limit, transient HTTP retry
    and encoding handling are inherited from BeautifulSoupScraper. PDF parsing
    stays in memory and never opens a local evidence path supplied by a URL.
    """
    import requests

    try:
        validate_url(url)
    except UnsafeURLError as exc:
        return {"url": url, "status": "error", "raw_content": "", "error": str(exc)}
    client = session or requests
    try:
        response = None
        for attempt in (1, 2):
            try:
                # Pinned Scraper.__init__ configures this header on its HTTP
                # session; pass it explicitly through this narrow adapter.
                response = client.get(url, timeout=timeout, headers={"User-Agent": user_agent})
            except requests.RequestException:
                if attempt == 1:
                    time.sleep(1)
                    continue
                raise
            if response.status_code in RETRYABLE_STATUS_CODES and attempt == 1:
                time.sleep(1)
                continue
            break
        response.raise_for_status()
        declared_length = response.headers.get("Content-Length")
        try:
            too_large = int(str(declared_length).strip()) > MAX_CONTENT_BYTES
        except (ValueError, TypeError):
            too_large = False
        if too_large or len(response.content) > MAX_CONTENT_BYTES:
            return {"url": url, "status": "unavailable", "raw_content": "", "error": "Source exceeds 10 MiB"}
        content_type = response.headers.get("Content-Type", "")
        is_pdf = "application/pdf" in content_type.lower() or response.content.startswith(b"%PDF")
        if is_pdf:
            # The upstream PyMuPDFScraper joins every PDF page. PyMuPDF is
            # already provided by the existing document stack; no model calls.
            import fitz
            with fitz.open(stream=response.content, filetype="pdf") as document:
                text = "\n".join(page.get_text() for page in document)
                title = (document.metadata or {}).get("title") or ""
            kind = "pdf"
        else:
            from bs4 import BeautifulSoup
            encoding = response.encoding if "charset" in content_type.lower() else None
            soup = BeautifulSoup(response.content, "lxml", from_encoding=encoding)
            title = soup.title.get_text(strip=True) if soup.title else ""
            text = get_text_from_soup(clean_soup(soup))
            kind = "webpage"
            if _looks_like_unextracted_pdf(text):
                # The original bytes are already available in this adapter;
                # perform upstream's PDF fallback without another HTTP fetch.
                import fitz
                with fitz.open(stream=response.content, filetype="pdf") as document:
                    text = "\n".join(page.get_text() for page in document)
                    title = (document.metadata or {}).get("title") or title
                kind = "pdf"
        if not text or len(text) < 100:
            reason = "Content too short or empty"
        elif _looks_like_block_page(text):
            reason = "Anti-bot/challenge page detected"
        elif _looks_like_word_list(text):
            reason = "Word-list-like content detected"
        else:
            reason = None
        if reason:
            return {"url": url, "title": title, "status": "error", "raw_content": "",
                    "content_kind": kind, "error": reason}
        return {"url": url, "title": title, "raw_content": text.strip(), "content_kind": kind,
                "status": "ok" if text.strip() else "no_evidence", "requires_scraping": False,
                "full_content": bool(text.strip())}
    except Exception as exc:
        logger.warning("Source fetch failed: type=%s", type(exc).__name__)
        return {"url": url, "status": "error", "raw_content": "",
                "error": f"Source read failed ({type(exc).__name__})"}


def search_rag(
    query: str,
    top_k: int = 5,
    timeout: float | None = None,
    min_relevance: float = 0.3,
    task_type: TaskType = TaskType.PAPER_DISCOVERY,
    client: Retriever | None = None,
) -> RetrievalResponse:
    """Call BI_Reasearch through its public evidence contract.

    ``min_relevance`` is retained temporarily for call-site compatibility.  M4
    deliberately does not apply a second, consumer-side threshold because the
    provider owns score semantics and retrieval policy.
    """
    import queue
    import threading

    del min_relevance
    # The first request may need to load SentenceTransformer plus three FAISS
    # indices. On the reference laptop this cold start is slightly above 60s,
    # while warm retrieval is fast. Keep the boundary configurable and do not
    # misclassify a valid cold start as an unavailable knowledge base.
    effective_timeout = (
        timeout
        if timeout is not None
        else float(os.getenv("RAG_TIMEOUT_SECONDS", "120"))
    )
    if effective_timeout <= 0:
        raise ValueError("RAG timeout must be greater than zero")
    request = RetrievalRequest(
        query=query,
        task_type=task_type,
        top_k=top_k,
    )
    retriever = client or get_default_rag_client()
    result_queue: queue.Queue[RetrievalResponse] = queue.Queue(maxsize=1)

    def _do_search() -> None:
        try:
            response = retriever.retrieve(request)
            if not isinstance(response, RetrievalResponse):
                raise TypeError("RAG client must return RetrievalResponse")
            result_queue.put_nowait(response)
        except Exception as exc:
            logger.exception("RAG contract call failed")
            result_queue.put_nowait(
                RetrievalResponse.error(
                    query=query,
                    error_code="RAG_CLIENT_ERROR",
                    message=str(exc),
                )
            )

    thread = threading.Thread(target=_do_search, daemon=True)
    thread.start()
    thread.join(timeout=effective_timeout)
    if thread.is_alive():
        logger.warning("RAG retrieval timed out after %ss", effective_timeout)
        return RetrievalResponse.unavailable(
            query=query,
            error_code="RAG_TIMEOUT",
            message=f"RAG retrieval exceeded {effective_timeout} seconds",
        )
    if result_queue.empty():
        return RetrievalResponse.error(
            query=query,
            error_code="RAG_EMPTY_QUEUE",
            message="RAG worker exited without a response",
        )
    return result_queue.get_nowait()


# The following HTML cleaning/text helpers are copied from pinned GPT Researcher
# scraper/utils.py (Apache-2.0); only their imports are moved locally.
import bs4
from bs4 import BeautifulSoup


def clean_soup(soup: BeautifulSoup) -> BeautifulSoup:
    """Clean the soup by removing unwanted tags"""
    for tag in soup.find_all(
        [
            "script",
            "style",
            "footer",
            "header",
            "nav",
            "menu",
            "sidebar",
            "svg",
        ]
    ):
        tag.decompose()

    disallowed_class_set = {"nav", "menu", "sidebar", "footer"}

    # clean tags with certain classes
    def does_tag_have_disallowed_class(elem) -> bool:
        if not isinstance(elem, bs4.Tag):
            return False

        return any(
            cls_name in disallowed_class_set for cls_name in elem.get("class", [])
        )

    for tag in soup.find_all(does_tag_have_disallowed_class):
        tag.decompose()

    return soup


_BLOCK_TAGS = frozenset(
    "address article aside blockquote body caption center dd details dialog dir div dl dt"
    " fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 head header hgroup hr html"
    " legend li listing main menu nav ol optgroup option p plaintext pre search section"
    " summary table tbody td textarea tfoot th thead title tr ul xmp".split()
)


_PREFORMATTED_TAGS = frozenset(("listing", "plaintext", "pre", "textarea", "xmp"))


_BOX_TAGS = frozenset(("button", "select"))


_HTML_WHITESPACE = re.compile(r"[ \t\n\r\f]+")


def _block_lines(soup: BeautifulSoup) -> list[str]:
    """Return the text of the soup as one line per block element.

    ``soup.get_text(separator="\\n")`` puts every text node on its own line, so
    a link or an emphasis split the sentence, and even the word, it sat in.
    """
    lines: list[str] = []
    line: list[str] = []

    def end_line() -> None:
        text = _HTML_WHITESPACE.sub(" ", "".join(line)).strip(" ")
        line.clear()
        if text.strip():
            lines.append(text)

    # An explicit stack, so deeply nested markup cannot exhaust the recursion limit.
    stack: list[tuple[bs4.PageElement, str]] = [(soup, "visit")]
    while stack:
        node, action = stack.pop()
        if action == "end_line":
            end_line()
        elif action == "space":
            line.append(" ")
        elif isinstance(node, bs4.Tag):
            if node.name == "br":
                end_line()
            elif node.name in _PREFORMATTED_TAGS:
                end_line()
                text = node.get_text().strip("\n")
                if text.strip():
                    lines.append(text)
            else:
                if node.name in _BLOCK_TAGS:
                    end_line()
                    stack.append((node, "end_line"))
                elif node.name in _BOX_TAGS:
                    line.append(" ")
                    stack.append((node, "space"))
                stack.extend((child, "visit") for child in reversed(node.contents))
        # Script, style, template and comment strings are subclasses and are
        # not page text, the same filter get_text() applies by default.
        elif type(node) in (bs4.NavigableString, bs4.CData):
            line.append(str(node))
    end_line()
    return lines


def get_text_from_soup(soup: BeautifulSoup) -> str:
    """Get the relevant text from the soup with improved filtering"""
    if soup is None:
        return ""
    text = "\n".join(_block_lines(soup))
    # Remove excess whitespace
    text = re.sub(r"\s{2,}", " ", text)
    return text
