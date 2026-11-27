"""BI provenance sidecars for the pinned GPT context selection functions.

The adapters only retain document identity. They do not select, rank, trim,
deduplicate, or change the native formatted context.
"""
from __future__ import annotations

import copy

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document

from src.agent.gpt_context_retriever import SearchAPIRetriever
from src.agent.gpt_native_prompts import PromptFamily


PAGE_INDEX_KEY = "_bi_page_index"


class BIPageRetriever(SearchAPIRetriever):
    """Attach per-call input identity after native document conversion."""

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        docs = super()._get_relevant_documents(query, run_manager=run_manager)
        for index, doc in enumerate(docs):
            doc.metadata[PAGE_INDEX_KEY] = index
        return docs


class RecordingPromptFamily:
    """Record native selection at the formatter boundary, without rewriting it."""

    def __init__(self, pages: list[dict]):
        self._pages = copy.deepcopy(pages)
        self.selected_pages: list[dict] = []

    def pretty_print_docs(self, docs: list[Document], top_n: int | None = None) -> str:
        selected = []
        for index, doc in enumerate(docs):
            if top_n is not None and index >= top_n:
                continue
            page_index = doc.metadata[PAGE_INDEX_KEY]
            if type(page_index) is not int or not 0 <= page_index < len(self._pages):
                raise ValueError("Native context document lost its BI source identity")
            page = copy.deepcopy(self._pages[page_index])
            page["raw_content"] = doc.page_content
            selected.append(page)
        context = PromptFamily.pretty_print_docs(docs, top_n)
        self.selected_pages = selected
        return context


class JevError(RuntimeError):
    """Native catch type retained without importing an optional service."""


class OutOfScopeJevContextCompressor:
    """Unreachable through the product's keyword/none-only context entry point."""

    def __init__(self, *args, **kwargs):
        # Deliberately not JevError: unsupported product modes must not silently
        # fall back to a different algorithm when this dependency is reached.
        raise ValueError("Jev context filtering is outside this product scope")
