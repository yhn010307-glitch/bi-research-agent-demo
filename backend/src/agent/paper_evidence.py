"""PaperQA2 evidence boundary, adapted from 57e89f7223b0960d5ee5ea048c69e3c47e088572.

Source: src/paperqa/{types,core,docs,settings,prompts}.py (Apache-2.0).
Doc -> Text -> Context retains the original source separately from a query's
summary and relevance score. Local adapters preserve BI_Reasearch identities,
metadata and synchronous shared model callbacks; no upstream runtime is loaded.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any, Callable

from src.agent.llm_gateway import EmptyLLMResponseError, LLMResponseError
from src.agent.source_text import strip_source_citations


# Pinned paperqa/prompts.py::summary_json_{prompt,system_prompt}.
SUMMARY_PROMPT = "Excerpt from {citation}\n\n---\n\n{text}\n\n---\n\nQuestion: {question}"
SUMMARY_SYSTEM_PROMPT = (
    "Provide a summary of the relevant information"
    " that could help answer the question based on the excerpt."
    " Your summary, combined with many others,"
    " will be given to the model to generate an answer."
    " Respond with the following JSON format:"
    '\n\n{{\n  "summary": "...",\n  "relevance_score": 0-10\n}}'
    "\n\nwhere `summary` is relevant information from the text - {summary_length}."
    " `relevance_score` is an integer 0-10 for the relevance of `summary` to the question."
    "\n\nThe excerpt may or may not contain relevant information."
    " If not, leave `summary` empty, and make `relevance_score` be 0."
)


def _strip_summary_citations(text: str) -> str:
    # paperqa/utils.py::strip_citations, called by core._map_fxn_summary.
    citation_regex = r"\b[\w\-]+\set\sal\.\s\([0-9]{4}\)|\((?:[^\)]*?[a-zA-Z][^\)]*?[0-9]{4}[^\)]*?)\)"
    return strip_source_citations(re.sub(citation_regex, "", text, flags=re.MULTILINE))


def _digest(value: Any, algorithm: str = "sha256") -> str:
    return hashlib.new(algorithm, json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _string(value: Any, name: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ValueError(f"{name} must be {'a string' if empty else 'nonempty text'}")
    return value


def _metadata(value: Any, name: str = "metadata") -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain finite JSON values") from exc
    return copy.deepcopy(value)


def _payload(value: Any, required: set[str], allowed: set[str] | None = None) -> dict:
    if not isinstance(value, dict) or not required.issubset(value):
        raise ValueError("Incomplete evidence snapshot object")
    if set(value) - (allowed if allowed is not None else required):
        raise ValueError("Unknown evidence snapshot fields")
    return value


def _strings(value: Any, name: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(v, str) or not v for v in value):
        raise ValueError(f"{name} must be a list of identifiers")
    if len(value) != len(set(value)):
        raise ValueError(f"{name} contains duplicate identifiers")
    return list(value)


def source_key(metadata: dict) -> list[str]:
    """The existing BI_Agent citation identity; never replace it with a summary ID."""
    if metadata.get("evidence_id"):
        return [_string(metadata.get("corpus_version"), "corpus_version"),
                _string(metadata["evidence_id"], "evidence_id")]
    return ["web", _string(metadata.get("url"), "source URL")]


def _validate_registry_literature(row: dict, contexts: list) -> None:
    """Bind displayed references to the originals, not just to a numeric key.

    Retrieval scores and query observations can change. Compare stable source
    identity plus bibliography fields actually present in original metadata;
    an absent title/DOI is not inferred from a citation string.
    """
    from src.db.models import Literature
    try:
        literature = Literature(**_metadata(row["literature"], "reference literature"))
    except TypeError as exc:
        raise ValueError("Invalid reference literature fields") from exc
    key = row["source_key"]
    is_rag = any(context.text.metadata.get("evidence_id") for context in contexts)
    if not is_rag:
        if literature.url != key[1]:
            raise ValueError("Reference literature URL does not match its source identity")
    elif [literature.corpus_version, literature.evidence_id] != key:
        raise ValueError("Reference literature corpus/evidence identity does not match its source")
    observations = []
    for context in contexts:
        for metadata in (context.text.metadata, context.text.doc.metadata, context.retrieval_metadata):
            if not metadata:
                continue
            if metadata.get("evidence_id") or metadata.get("url"):
                if source_key(metadata) != key:
                    raise ValueError("Context metadata does not match its registered source identity")
            observations.append(metadata)
            if isinstance(metadata.get("citation"), dict):
                observations.append(metadata["citation"])
    for name in ("title", "doi", "paper_id", "pdf_page_start", "pdf_page_end", "section_title"):
        known = [metadata[name] for metadata in observations
                 if metadata.get(name) is not None and metadata.get(name) != ""]
        if known and getattr(literature, name) not in known:
            raise ValueError(f"Reference literature {name} does not match original metadata")


@dataclass
class Doc:
    dockey: str
    citation: str
    metadata: dict = field(default_factory=dict)
    content_hash: str | None = None

    def __post_init__(self):
        _string(self.dockey, "dockey")
        _string(self.citation, "citation")
        self.metadata = _metadata(self.metadata)
        if self.content_hash is not None:
            _string(self.content_hash, "content_hash")

    def to_dict(self):
        return {"dockey": self.dockey, "citation": self.citation,
                "metadata": copy.deepcopy(self.metadata), "content_hash": self.content_hash}

    @classmethod
    def from_dict(cls, value):
        return cls(**_payload(value, {"dockey", "citation", "metadata", "content_hash"}))


@dataclass
class Text:
    name: str
    text: str
    doc: Doc
    metadata: dict = field(default_factory=dict)

    def __post_init__(self):
        _string(self.name, "text name")
        _string(self.text, "original text")
        if not isinstance(self.doc, Doc):
            raise ValueError("Text.doc must be a Doc")
        self.doc = Doc.from_dict(self.doc.to_dict())
        self.metadata = _metadata(self.metadata)

    def to_dict(self):
        return {"name": self.name, "text": self.text, "doc": self.doc.to_dict(),
                "metadata": copy.deepcopy(self.metadata)}

    @classmethod
    def from_dict(cls, value):
        data = _payload(value, {"name", "text", "doc", "metadata"})
        return cls(data["name"], data["text"], Doc.from_dict(data["doc"]), data["metadata"])


@dataclass
class Context:
    question: str
    context: str
    text: Text
    score: int
    id: str = ""
    retrieval_metadata: dict = field(default_factory=dict)

    def __post_init__(self):
        _string(self.question, "context question")
        self.context = _string(self.context, "summary", empty=True).strip()
        if not isinstance(self.text, Text):
            raise ValueError("Context.text must be a Text")
        self.text = Text.from_dict(self.text.to_dict())
        self.retrieval_metadata = _metadata(self.retrieval_metadata, "retrieval_metadata")
        if type(self.score) is not int or not 0 <= self.score <= 10:
            raise ValueError("Relevance score must be an integer from 0 to 10")
        if self.score > 0 and not self.context:
            raise ValueError("A relevant context must contain a summary")
        if not self.id:
            # Upstream permits explicit Context IDs. Include source and original
            # text too so two sources with identical summaries cannot collide.
            self.id = "pqac-" + _digest([self.question, self.text.doc.dockey,
                                      self.text.name, self.text.text, self.context])[:24]
        _string(self.id, "context id")

    def to_dict(self):
        return {"id": self.id, "question": self.question, "context": self.context,
                "text": self.text.to_dict(), "score": self.score,
                "retrieval_metadata": copy.deepcopy(self.retrieval_metadata)}

    @classmethod
    def from_dict(cls, value):
        required = {"id", "question", "context", "text", "score"}
        data = _payload(value, required, required | {"retrieval_metadata"})
        return cls(question=data["question"], context=data["context"], text=Text.from_dict(data["text"]),
                   score=data["score"], id=_string(data["id"], "context id"),
                   retrieval_metadata=data.get("retrieval_metadata", {}))


@dataclass
class EvidenceFailure:
    question: str
    source: str
    stage: str
    attempt: int
    error_type: str
    message: str

    def __post_init__(self):
        for key in ("question", "source", "stage", "error_type", "message"):
            _string(getattr(self, key), key)
        if type(self.attempt) is not int or self.attempt not in (1, 2):
            raise ValueError("Evidence failure attempt must be 1 or 2")

    def to_dict(self):
        return dict(vars(self))

    @classmethod
    def from_dict(cls, value):
        return cls(**_payload(value, {"question", "source", "stage", "attempt", "error_type", "message"}))


@dataclass
class EvidenceSession:
    question: str
    config_md5: str
    contexts: list[Context] = field(default_factory=list)
    texts: list[Text] = field(default_factory=list)
    failures: list[EvidenceFailure] = field(default_factory=list)
    selected_context_ids: list[str] = field(default_factory=list)
    reference_registry: list[dict] = field(default_factory=list)
    raw_answer: str = ""
    answer: str = ""
    used_context_ids: list[str] = field(default_factory=list)
    schema_version: int = 1
    rejected_contexts: list[Context] = field(default_factory=list)
    section_runs: list[dict] = field(default_factory=list)

    def to_dict(self):
        value = {"schema_version": self.schema_version, "question": self.question,
            "config_md5": self.config_md5, "contexts": [c.to_dict() for c in self.contexts],
            "texts": [t.to_dict() for t in self.texts], "failures": [f.to_dict() for f in self.failures],
            "selected_context_ids": list(self.selected_context_ids),
            "reference_registry": copy.deepcopy(self.reference_registry), "raw_answer": self.raw_answer,
            "answer": self.answer, "used_context_ids": list(self.used_context_ids),
            "rejected_contexts": [c.to_dict() for c in self.rejected_contexts]}
        if self.section_runs:
            value["section_runs"] = copy.deepcopy(self.section_runs)
        # Also validate caller-written selection/registry at the persistence boundary.
        type(self).from_dict(value)
        return value

    @classmethod
    def from_dict(cls, value):
        required = {"schema_version", "question", "config_md5", "contexts", "texts", "failures",
                    "selected_context_ids", "reference_registry", "raw_answer", "answer", "used_context_ids"}
        data = _payload(value, required, required | {"rejected_contexts", "section_runs"})
        if type(data["schema_version"]) is not int or data["schema_version"] != 1:
            raise ValueError("Unsupported evidence snapshot schema")
        _string(data["question"], "session question")
        _string(data["config_md5"], "config_md5")
        for key in ("contexts", "texts", "failures", "reference_registry", "rejected_contexts"):
            if not isinstance(data.get(key, []), list):
                raise ValueError(f"{key} must be a list")
        texts = [Text.from_dict(t) for t in data["texts"]]
        contexts = [Context.from_dict(c) for c in data["contexts"]]
        rejected = [Context.from_dict(c) for c in data.get("rejected_contexts", [])]
        failures = [EvidenceFailure.from_dict(f) for f in data["failures"]]
        text_by_name = {t.name: t for t in texts}
        if len(text_by_name) != len(texts):
            raise ValueError("Duplicate original text names")
        context_by_id = {c.id: c for c in contexts}
        if len(context_by_id) != len(contexts) or len({c.id for c in contexts + rejected}) != len(contexts + rejected):
            raise ValueError("Duplicate context ids")
        for c in contexts + rejected:
            if c.text.name not in text_by_name or c.text.to_dict() != text_by_name[c.text.name].to_dict():
                raise ValueError("Context original text is missing or inconsistent")
        if any(c.score <= 0 for c in contexts) or any(c.score != 0 for c in rejected):
            raise ValueError("Relevant and rejected contexts have inconsistent scores")
        selected = _strings(data["selected_context_ids"], "selected_context_ids")
        used = _strings(data["used_context_ids"], "used_context_ids")
        if not set(selected).issubset(context_by_id) or not set(used).issubset(selected):
            raise ValueError("Selected/used context is not registered")
        registry, registered_ids, numbers = [], set(), set()
        for entry in data["reference_registry"]:
            row = _payload(entry, {"number", "source_key", "context_ids", "literature"})
            if type(row["number"]) is not int or row["number"] <= 0 or row["number"] in numbers:
                raise ValueError("Invalid or duplicate reference number")
            numbers.add(row["number"])
            keys = row["source_key"]
            if not isinstance(keys, list) or len(keys) != 2 or any(not isinstance(k, str) or not k for k in keys):
                raise ValueError("Invalid reference source_key")
            ids = _strings(row["context_ids"], "reference context_ids")
            if not ids or not set(ids).issubset(selected):
                raise ValueError("Reference context must belong to the answer selection")
            if registered_ids.intersection(ids):
                raise ValueError("A context cannot belong to two reference entries")
            if any(source_key(context_by_id[key].text.metadata) != keys for key in ids):
                raise ValueError("Reference source identity does not match its context")
            _validate_registry_literature(row, [context_by_id[key] for key in ids])
            registered_ids.update(ids)
            registry.append(copy.deepcopy(row))
        if registry and registered_ids != set(selected):
            raise ValueError("Reference registry does not cover the answer selection")
        if not set(used).issubset(registered_ids):
            raise ValueError("Used context has no reference registry entry")
        answer = _string(data["answer"], "answer", empty=True)
        if answer:
            # PQASession.used_contexts is computed from its answer in PaperQA.
            # A serialized copy must not disagree with the source relationship.
            from src.agent.citation_registry import used_context_ids
            if set(used_context_ids(answer, registry)) != set(used):
                raise ValueError("Used context ids do not match the saved answer")
        elif used:
            raise ValueError("An empty answer cannot contain used context ids")
        from src.agent.storm_sections import validate_section_runs
        runs = copy.deepcopy(data.get("section_runs", []))
        validate_section_runs(runs, contexts, registry)
        return cls(question=data["question"], config_md5=data["config_md5"], contexts=contexts, texts=texts,
            failures=failures, selected_context_ids=selected, reference_registry=registry,
            raw_answer=_string(data["raw_answer"], "raw_answer", empty=True),
            answer=answer, used_context_ids=used,
            rejected_contexts=rejected, section_runs=runs)


def evidence_config_md5(config) -> str:
    return _digest({key: getattr(config, key, None) for key in ("llm_provider", "llm_model_id",
        "evidence_k", "answer_max_sources",
        "evidence_relevance_score_cutoff", "evidence_summary_length")}, "md5")


def select_contexts(contexts: list[Context], config) -> list[Context]:
    """Pinned Settings.context_serializer order, cap, and relevance cutoff."""
    ranked = sorted(contexts, key=lambda c: (-c.score, c.text.name))[:config.answer_max_sources]
    return [c for c in ranked if c.score > 0 and c.score >= config.evidence_relevance_score_cutoff]


def _text_from_page(page: dict) -> Text:
    metadata = _metadata(page, "source page")
    raw = _string(page.get("raw_content"), "raw_content")
    citation_data = page.get("citation") if isinstance(page.get("citation"), dict) else {}
    # Some public contracts nest the citation locator; retain both shapes.
    for key in ("evidence_id", "paper_id", "pdf_sha256", "corpus_version", "url"):
        if not metadata.get(key) and citation_data.get(key):
            metadata[key] = citation_data[key]
    key = source_key(metadata)
    metadata["selected_text_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    document_identity = (["rag", key[0], str(metadata.get("paper_id") or metadata.get("pdf_sha256") or key[1])]
                         if metadata.get("evidence_id") else ["web", key[1]])
    doc_hash = metadata.get("pdf_sha256") or metadata.get("document_hash") or metadata.get("content_hash")
    citation = (page.get("citation") if isinstance(page.get("citation"), str) else None)
    citation = citation or citation_data.get("formatted_citation") or metadata.get("url") or metadata.get("title") or key[1]
    doc = Doc(dockey=json.dumps(document_identity, ensure_ascii=False, separators=(",", ":")),
              citation=citation, metadata=metadata, content_hash=doc_hash)
    name = json.dumps(key, ensure_ascii=False, separators=(",", ":")) + ":" + metadata["selected_text_sha256"]
    return Text(name=name, text=raw, doc=doc, metadata=metadata)


class EvidenceProcessor:
    def __init__(self, call_json: Callable, config, session: EvidenceSession):
        self.call_json, self.config, self.session = call_json, config, session
        self._cache: dict[tuple[str, str], Context | None] = {
            (c.question, c.text.name): c for c in session.contexts + session.rejected_contexts}
        for failure in session.failures:
            self._cache.setdefault((failure.question, failure.source), None)

    def gather(self, question: str, pages: list[dict]) -> list[Context]:
        question = _string(question, "evidence question")
        candidates, seen = [], set()
        existing = {text.name: text for text in self.session.texts}
        for index, page in enumerate(pages):
            try:
                text = _text_from_page(page)
            except (ValueError, TypeError) as exc:
                self.session.failures.append(EvidenceFailure(question, f"input:{index}", "input", 1,
                    type(exc).__name__, str(exc) or "Invalid source page"))
                continue
            # Keep every provided original, even candidates outside evidence_k.
            retrieval_metadata = copy.deepcopy(text.metadata)
            if text.name not in existing:
                self.session.texts.append(text)
                existing[text.name] = text
            else:
                # The original is canonical; relevance/retrieval observations
                # belong to a question's Context (an upstream allowed extra).
                text = existing[text.name]
            if text.name not in seen:
                candidates.append((text, retrieval_metadata))
                seen.add(text.name)
        output = []
        for text, retrieval_metadata in candidates[:self.config.evidence_k]:
            cache_key = question, text.name
            if cache_key in self._cache:
                cached = self._cache[cache_key]
                if cached is not None:
                    cached.retrieval_metadata = copy.deepcopy(retrieval_metadata)
                    if cached.score > 0:
                        output.append(cached)
                continue
            prompt = SUMMARY_PROMPT.format(citation=f"{text.name}: {text.doc.citation}",
                text=strip_source_citations(text.text).strip("\n"), question=question)
            system = SUMMARY_SYSTEM_PROMPT.format(summary_length=self.config.evidence_summary_length)
            for attempt in (1, 2):
                error = None
                try:
                    result = self.call_json(prompt, system=system)
                    if not isinstance(result, dict) or "summary" not in result or "relevance_score" not in result:
                        raise LLMResponseError("Evidence JSON requires summary and relevance_score")
                    try:
                        summary = _string(result["summary"], "summary", empty=True)
                        context = Context(question=question, context=_strip_summary_citations(summary),
                                          text=text, score=result["relevance_score"],
                                          retrieval_metadata=retrieval_metadata)
                    except ValueError as exc:
                        raise LLMResponseError(str(exc)) from exc
                except EmptyLLMResponseError as exc:
                    # The shared gateway has already exhausted its request
                    # retry budget; never multiply it with a second outer call.
                    stage = "empty_response"
                    error = exc
                except LLMResponseError as exc:
                    if attempt == 1:
                        continue
                    stage = "parse"
                    error = exc
                except Exception as exc:
                    stage = "transport"
                    error = exc
                else:
                    self._cache[cache_key] = context
                    if context.score > 0:
                        self.session.contexts.append(context)
                        output.append(context)
                    else:
                        self.session.rejected_contexts.append(context)
                    break
                failure = EvidenceFailure(question, text.name, stage, attempt,
                    type(error).__name__, str(error) or "Evidence processing failed")
                self.session.failures.append(failure)
                self._cache[cache_key] = None
                break
        return output
