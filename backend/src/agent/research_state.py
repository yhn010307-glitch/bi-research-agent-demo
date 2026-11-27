"""BI product provenance for GPT research contexts, without evidence scoring.

GPT Researcher skills/researcher.py joins query-selected original contexts.
This versioned SQLite representation is a local product adapter, not a second
research algorithm. Old v1 snapshots are decoded only by load_archive().
"""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass, field
import hashlib
import json
from types import SimpleNamespace

from src.db.models import Literature
from src.agent.gpt_source_observer import observe_report_sources, native_source_identifier


def source_key(page):
    values = ([page.get("corpus_version"), page.get("evidence_id")]
              if page.get("evidence_id") else ["web", page.get("url")])
    if any(not isinstance(v, str) or not v.strip() for v in values):
        raise ValueError("Source requires an existing corpus/evidence identity or URL")
    return values


def literature_key(literature):
    return ([literature.corpus_version, literature.evidence_id] if literature.evidence_id
            else ["web", literature.url])


def _identity(question, page, schema_version=2):
    stable = {key: page[key] for key in ("title", "authors", "author", "year", "doi", "journal",
        "paper_id", "pdf_page_start", "pdf_page_end", "section_title", "chunk_id", "pdf_path",
        "pdf_sha256", "citation") if key in page}
    if schema_version == 3:
        stable["native_source"] = native_source_identifier(page)
    raw = json.dumps([question, source_key(page), page["raw_content"], stable], ensure_ascii=False, sort_keys=True)
    return "gptc-" + hashlib.sha256(raw.encode()).hexdigest()[:24]


def _check_bibliography(page, literature):
    for field in ("title", "doi", "journal", "paper_id", "pdf_page_start", "pdf_page_end", "section_title"):
        if page.get(field) not in (None, "") and getattr(literature, field) != page[field]:
            raise ValueError("Source bibliography fields differ from original metadata")
    if page.get("year") not in (None, "") and str(page["year"]) != literature.year:
        raise ValueError("Source year differs from original metadata")
    author = ", ".join(page["authors"]) if page.get("authors") else page.get("author")
    if author and author != literature.author:
        raise ValueError("Source author differs from original metadata")


@dataclass
class ResearchPassage:
    id: str
    question: str
    page: dict
    literature: dict

    @property
    def context(self):
        return self.page["raw_content"]

    @property
    def text(self):
        # Stable read interface used by existing session revision tools.
        return SimpleNamespace(metadata=self.page, text=self.context,
            name="|".join(source_key(self.page)),
            doc=SimpleNamespace(citation=Literature(**self.literature).to_reference_string()))

    def to_dict(self):
        return copy.deepcopy(asdict(self))


@dataclass
class ResearchState:
    question: str
    config_fingerprint: str
    contexts: list[ResearchPassage] = field(default_factory=list)
    reference_registry: list[dict] = field(default_factory=list)
    failures: list[dict] = field(default_factory=list)
    raw_answer: str = ""
    answer: str = ""
    used_context_ids: list[str] = field(default_factory=list)
    section_runs: list[dict] = field(default_factory=list)
    schema_version: int = 3
    citation_observation: dict = field(default_factory=lambda: observe_report_sources("", []))

    @property
    def selected_context_ids(self):
        return [c.id for c in self.contexts]

    def add_pages(self, question, pages, literatures):
        by_source = {tuple(literature_key(lit)): lit for lit in literatures}
        pending = list(self.contexts)
        output = []
        for page in pages:
            if not isinstance(page.get("raw_content"), str) or not page["raw_content"].strip():
                continue
            key = source_key(page)
            literature = by_source.get(tuple(key))
            if literature is None:
                raise ValueError("Selected original has no matching source metadata")
            _check_bibliography(page, literature)
            cid = _identity(question, page, self.schema_version)
            current = next((c for c in pending if c.id == cid), None)
            if current is None:
                current = ResearchPassage(cid, question, copy.deepcopy(page), asdict(literature))
                pending.append(current)
            output.append(current)
        candidate = ResearchState(self.question, self.config_fingerprint, contexts=pending,
                                  schema_version=self.schema_version)
        candidate.rebuild_registry()
        self.contexts, self.reference_registry = pending, candidate.reference_registry
        return output

    def rebuild_registry(self):
        grouped = {}
        for context in self.contexts:
            grouped.setdefault(tuple(source_key(context.page)), []).append(context)
        self.reference_registry = []
        for key, contexts in grouped.items():
            lit = Literature(**copy.deepcopy(contexts[0].literature))
            lit.raw_content = "\n\n".join(dict.fromkeys(c.context for c in contexts))
            lit.abstract = lit.raw_content
            lit.extraction = None
            lit.evidence_context_ids = [c.id for c in contexts]
            self.reference_registry.append({"number": len(self.reference_registry) + 1,
                "source_key": list(key), "context_ids": lit.evidence_context_ids,
                "literature": asdict(lit)})
            if self.schema_version == 3:
                self.reference_registry[-1]["native_sources"] = list(dict.fromkeys(
                    native_source_identifier(context.page) for context in contexts))

    def set_answer(self, answer):
        """Refresh the version's relationship record without rewriting prose."""
        self.answer = answer
        if self.schema_version == 3:
            self.citation_observation = observe_report_sources(answer, self.reference_registry)
            self.used_context_ids = list(self.citation_observation["used_context_ids"])
        else:
            from src.agent.citation_registry import used_context_ids
            self.used_context_ids = used_context_ids(answer, self.reference_registry)

    def to_dict(self):
        value = self._plain()
        return self.from_dict(value)._plain()

    def _plain(self):
        value = copy.deepcopy(asdict(self))
        if self.schema_version == 2:
            value.pop("citation_observation")
        value["selected_context_ids"] = self.selected_context_ids
        return value

    @classmethod
    def from_dict(cls, value):
        required = {"question", "config_fingerprint", "contexts", "reference_registry", "failures",
                    "raw_answer", "answer", "used_context_ids", "section_runs", "schema_version", "selected_context_ids"}
        version = value.get("schema_version") if isinstance(value, dict) else None
        if version == 3:
            required.add("citation_observation")
        if not isinstance(value, dict) or set(value) != required or type(version) is not int or version not in {2, 3}:
            raise ValueError("Invalid GPT research snapshot schema")
        data = copy.deepcopy(value)
        for name in ("question", "config_fingerprint", "raw_answer", "answer"):
            if not isinstance(data[name], str) or (name in {"question", "config_fingerprint"} and not data[name].strip()):
                raise ValueError("Invalid research snapshot text")
        for name in ("contexts", "reference_registry", "failures", "used_context_ids", "section_runs", "selected_context_ids"):
            if not isinstance(data[name], list):
                raise ValueError("Invalid research snapshot list")
        contexts = []
        for row in data.pop("contexts"):
            if not isinstance(row, dict) or set(row) != {"id", "question", "page", "literature"}:
                raise ValueError("Invalid original context")
            if not isinstance(row["question"], str) or not row["question"].strip() or not isinstance(row["page"], dict):
                raise ValueError("Invalid original question/page")
            if not isinstance(row["page"].get("raw_content"), str) or not row["page"]["raw_content"].strip():
                raise ValueError("Missing original source content")
            if row["id"] != _identity(row["question"], row["page"], version):
                raise ValueError("Original context identity/content mismatch")
            lit = Literature(**row["literature"])
            if literature_key(lit) != source_key(row["page"]):
                raise ValueError("Source bibliography identity mismatch")
            _check_bibliography(row["page"], lit)
            contexts.append(ResearchPassage(**row))
        ids = [c.id for c in contexts]
        if len(set(ids)) != len(ids) or data.pop("selected_context_ids") != ids:
            raise ValueError("Selected original identities mismatch")
        registry = data.pop("reference_registry")
        result = cls(contexts=contexts, reference_registry=[], **data)
        result.rebuild_registry()
        if result.reference_registry != registry:
            raise ValueError("Source registry does not match original passages")
        for failure in result.failures:
            if not isinstance(failure, dict) or set(failure) != {"query", "stage", "error_type"} or any(
                    not isinstance(failure[k], str) or not failure[k].strip() for k in failure):
                raise ValueError("Invalid research failure record")
        section_ids = set()
        allowed_numbers = {r["number"] for r in registry}
        for run in result.section_runs:
            if not isinstance(run, dict) or set(run) != {"section_id", "title", "status", "error", "provided_numbers"}:
                raise ValueError("Invalid report section record")
            if type(run["section_id"]) is not int or run["section_id"] < 1 or run["section_id"] in section_ids:
                raise ValueError("Invalid or duplicate report section id")
            if not isinstance(run["title"], str) or not run["title"].strip():
                raise ValueError("Invalid report section title")
            if run["status"] not in {"pending", "generating", "completed", "failed"} or not isinstance(run["error"], str):
                raise ValueError("Invalid report section status/error")
            nums = run["provided_numbers"]
            if not isinstance(nums, list) or any(type(n) is not int for n in nums) or len(set(nums)) != len(nums) or not set(nums).issubset(allowed_numbers):
                raise ValueError("Invalid report section source numbers")
            section_ids.add(run["section_id"])
        if version == 3:
            observation = observe_report_sources(result.answer, registry)
            if result.citation_observation != observation or result.used_context_ids != observation["used_context_ids"]:
                raise ValueError("Saved native report/source observation mismatch")
        else:
            from src.agent.citation_registry import used_context_ids
            if result.used_context_ids != used_context_ids(result.answer, registry):
                raise ValueError("Saved report/source relationship mismatch")
        return result


def config_fingerprint(config):
    names = ("search_scope", "context_filter", "context_max_chars", "max_search_results_per_query", "rag_top_k")
    values = {n: getattr(config, n) for n in names}
    # Preserve every historical direct-research fingerprint. Enhanced runs
    # must still identify their extra tool strategy for future comparisons.
    if getattr(config, "mcp_strategy", "disabled") != "disabled":
        values["mcp_strategy"] = config.mcp_strategy
    raw = json.dumps(values, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def load_archive(value):
    """Read old snapshots without using their algorithm for new research."""
    if isinstance(value, dict) and value.get("schema_version") in {2, 3}:
        return ResearchState.from_dict(value)
    from src.agent.paper_evidence import EvidenceSession
    return EvidenceSession.from_dict(value)
