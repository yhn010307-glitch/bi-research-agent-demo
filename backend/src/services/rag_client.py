"""Narrow BI_Agent client for the BI_Reasearch retrieval contract.

The agent is allowed to see request/response/evidence objects only.  FAISS,
LangChain documents, embedding models, and index persistence remain owned by
BI_Reasearch.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from typing import Optional, Protocol


logger = logging.getLogger(__name__)


def _provider_root() -> Path:
    configured = os.getenv("BI_RESEARCH_PROJECT_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[4] / "BI_Reasearch"


PROVIDER_ROOT = _provider_root()
WORKSPACE_ROOT = PROVIDER_ROOT.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

# Both projects use the same data-only contract. A web-only installation can
# start without the external paper index or a checkout of the RAG project.
if PROVIDER_ROOT.is_dir():
    from BI_Reasearch.src.rag_contracts import (
        IndexType, RetrievalRequest, RetrievalResponse, RetrievalStatus, TaskType,
    )
else:
    from .rag_contracts import (
        IndexType, RetrievalRequest, RetrievalResponse, RetrievalStatus, TaskType,
    )


class Retriever(Protocol):
    """Minimal tool boundary used by ``search_rag`` and its tests."""

    def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
        ...


class RAGUnavailable(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class BIResearchRetriever:
    """Lazily load BI_Reasearch and expose only its public retrieval contract."""

    def __init__(self) -> None:
        self._retrieval_module = None
        self._index_module = None
        self._init_failure: Optional[tuple[str, str]] = None
        self._lock = threading.Lock()

    def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
        try:
            retrieval = self._ensure_initialized()
        except RAGUnavailable as exc:
            return RetrievalResponse.unavailable(
                query=request.query,
                route=_route_for(request.task_type),
                error_code=exc.code,
                message=str(exc),
            )
        except Exception as exc:
            logger.exception("BI_Reasearch initialization failed")
            return RetrievalResponse.error(
                query=request.query,
                route=_route_for(request.task_type),
                error_code="RAG_INITIALIZATION_ERROR",
                message=str(exc),
            )

        try:
            return retrieval.retrieve_contract(request)
        except Exception as exc:
            logger.exception("BI_Reasearch retrieval failed")
            return RetrievalResponse.error(
                query=request.query,
                route=_route_for(request.task_type),
                corpus_version=getattr(retrieval, "corpus_version", None),
                error_code="RAG_EXECUTION_ERROR",
                message=str(exc),
            )

    def _ensure_initialized(self):
        if self._retrieval_module is not None:
            return self._retrieval_module
        if self._init_failure is not None:
            raise RAGUnavailable(*self._init_failure)

        with self._lock:
            if self._retrieval_module is not None:
                return self._retrieval_module
            if self._init_failure is not None:
                raise RAGUnavailable(*self._init_failure)

            try:
                self._initialize()
            except RAGUnavailable as exc:
                self._init_failure = (exc.code, str(exc))
                raise
            return self._retrieval_module

    def _initialize(self) -> None:
        if not PROVIDER_ROOT.exists():
            raise RAGUnavailable(
                "RAG_PROVIDER_MISSING",
                f"BI_Reasearch project does not exist: {PROVIDER_ROOT}",
            )

        from BI_Reasearch.src.config import EmbeddingConfig, IndexConfig
        from BI_Reasearch.src.rag_modules.corpus_manifest import CorpusManifest

        corpus_root = Path(
            os.getenv("BI_RESEARCH_DATA_DIR", str(PROVIDER_ROOT / "data"))
        )
        index_dir = Path(
            os.getenv("BI_RESEARCH_INDEX_DIR", str(corpus_root / "indices"))
        )
        manifest = CorpusManifest(
            corpus_root=corpus_root,
            manifest_path=index_dir / "corpus_manifest.json",
        ).load()
        if not manifest.exists:
            raise RAGUnavailable(
                "RAG_MANIFEST_MISSING",
                "The persisted indices have no M3 corpus manifest; run the M5 rebuild first",
            )

        # Heavy model/FAISS imports happen only after the cheap version gate.
        from BI_Reasearch.src.rag_modules.index_construction import (
            IndexConstructionModule,
        )
        from BI_Reasearch.src.rag_modules.retrieval_optimization import (
            AcademicRetrievalModule,
        )

        local_model = os.getenv("BI_RESEARCH_EMBEDDING_MODEL") or str(
            PROVIDER_ROOT / "models" / "all-MiniLM-L6-v2"
        )
        embedding = EmbeddingConfig(
            local_model_path=local_model,
            device=os.getenv("EMBEDDING_DEVICE", "auto"),
        )
        index_config = IndexConfig(index_dir=index_dir)
        index_module = IndexConstructionModule(
            embedding_config=embedding,
            index_config=index_config,
        )
        indices = index_module.load_index() or {}
        required = {item.value for item in IndexType}
        missing = sorted(required - set(indices))
        if missing:
            raise RAGUnavailable(
                "RAG_INDEX_INCOMPLETE",
                f"Missing required RAG indices: {missing}",
            )

        self._index_module = index_module
        self._retrieval_module = AcademicRetrievalModule(
            indices=indices,
            embeddings=index_module.embedding_model,
            corpus_version=manifest.corpus_version,
        )
        logger.info(
            "BI_Reasearch contract client ready: corpus_version=%s",
            manifest.corpus_version,
        )


def _route_for(task_type: TaskType) -> IndexType:
    return {
        TaskType.PAPER_DISCOVERY: IndexType.ABSTRACT_KEYWORDS,
        TaskType.EVIDENCE_LOOKUP: IndexType.PARAGRAPH,
        TaskType.SECTION_CONTEXT: IndexType.SECTION,
    }[task_type]


_default_client: Optional[BIResearchRetriever] = None
_default_client_lock = threading.Lock()


def get_default_rag_client() -> BIResearchRetriever:
    global _default_client
    if _default_client is None:
        with _default_client_lock:
            if _default_client is None:
                _default_client = BIResearchRetriever()
    return _default_client


__all__ = [
    "BIResearchRetriever",
    "IndexType",
    "RetrievalRequest",
    "RetrievalResponse",
    "RetrievalStatus",
    "Retriever",
    "TaskType",
    "get_default_rag_client",
]
