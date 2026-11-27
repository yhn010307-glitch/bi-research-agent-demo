"""STORM section retrieval/writing adapters, pinned fb951af (MIT).

Maps StormInformationTable.retrieve_information and generate_section/update_section
onto the existing lexical selector, stable registry and shared provider gateway.
No additional embedding model or upstream runtime is installed.
"""
from __future__ import annotations

import re

from src.agent.citation_registry import (strip_reference_section,
    validate_registry_citations, _prose)
from src.agent.context_manager import bm25_scores
from src.agent.source_text import strip_source_citations


def _lexical_text(text):
    # Existing BM25 tokenizer uses whole Chinese sequences as a single token.
    # Adjacent pairs allow chapter phrases to match within Chinese sentences.
    return re.sub(r"[\u3400-\u9fff]+", lambda m: " ".join(
        m[0][i:i+2] for i in range(max(1, len(m[0])-1))), text)


def select_section_contexts(section, contexts, config):
    """Rank snippets for this chapter, then apply the per-chapter PaperQA cap.

    STORM uses cosine similarity; this project reuses its existing BM25 adapter.
    A zero lexical score falls back to question relevance, not a semantic claim.
    Multiple query summaries for an identical original consume only one slot.
    """
    candidates = [c for c in contexts if c.score > 0
                  and c.score >= config.evidence_relevance_score_cutoff]
    query = section.title + " " + (section.description or "")
    passages = [str(c.text.metadata.get("title") or "") + " " + c.context + " " + c.text.text
                for c in candidates]
    scores = bm25_scores(_lexical_text(query), [_lexical_text(p) for p in passages])
    ranked = sorted(zip(candidates, scores), key=lambda item: (-item[1], -item[0].score, item[0].id))
    selected, seen = [], set()
    for context, _ in ranked:
        if context.text.name not in seen:
            selected.append(context)
            seen.add(context.text.name)
        if len(selected) >= config.answer_max_sources:
            break
    return selected


def section_materials(contexts, registry, max_chars):
    """Whole source-labelled blocks only; store exactly the supplied IDs.

    STORM ConvToSection supplies original snippets. Numeric source citations are
    removed from a copy, and the registry number is applied outside that copy.
    """
    numbers = {cid: row["number"] for row in registry for cid in row["context_ids"]}
    blocks, supplied, omitted = [], [], []
    for context in contexts:
        block = (f"[{numbers[context.id]}] {context.text.doc.citation}\n"
                 f"Context ID: {context.id}\nQuestion: {context.question}\n"
                 f"Summary: {strip_source_citations(context.context)}\n"
                 f"Original excerpt:\n{strip_source_citations(context.text.text)}")
        if len("\n\n".join(blocks + [block])) <= max_chars:
            blocks.append(block)
            supplied.append(context.id)
        else:
            omitted.append(context.id)
    if contexts and not supplied:
        raise ValueError("章节证据超出上下文预算，没有完整来源块可供写作")
    return "\n\n".join(blocks), supplied, omitted


def clean_section(response, title, report_title):
    """Canonical H2 wrapper, rejecting output for a different chapter.

    Plain body is accepted because the program owns the heading. A model may
    echo the report title, but may not silently replace the requested chapter.
    Subheadings use H3 or deeper in the BI Markdown representation.
    """
    body = strip_reference_section(response).strip()
    if not body:
        raise ValueError("章节正文不能为空")
    lines = []
    for line, visible in zip(body.splitlines(), _prose(body).splitlines()):
        match = re.match(r"^ {0,3}(#{1,2})[ \t]+(.+?)\s*#*\s*$", visible)
        if match:
            # Masking identifies real structural lines, not the title's text.
            # STORM parse_article_into_dict retains the actual heading label.
            heading = re.match(r"^ {0,3}(#{1,2})[ \t]+(.+?)\s*#*\s*$", line)[2].strip()
            if heading == title or (match[1] == "#" and heading == report_title):
                continue
            raise ValueError(f"模型写入了非本章标题：{heading}")
        lines.append(line)
    body = "\n".join(lines).strip()
    if not body:
        raise ValueError("章节只有标题，没有正文")
    return f"## {title}\n\n{body}"


def report_sections(report):
    """Top-level chapter parser, ignoring headings inside fenced examples."""
    sections, title, lines = [], None, []
    body = strip_reference_section(report)
    for line, visible in zip(body.splitlines(), _prose(body).splitlines()):
        match = re.match(r"^ {0,3}##[ \t]+(.+?)\s*#*\s*$", visible)
        if match:
            if title is not None:
                sections.append((title, "\n".join(lines).strip()))
            title = re.match(r"^ {0,3}##[ \t]+(.+?)\s*#*\s*$", line)[1].strip()
            lines = []
        elif title is not None:
            lines.append(line)
    if title is not None:
        sections.append((title, "\n".join(lines).strip()))
    return sections


def validate_section_report(report, runs, registry):
    """Reject missing/duplicate/extra chapters and cross-chapter source leakage."""
    if not runs:
        return
    actual = report_sections(report)
    body = strip_reference_section(report)
    visible = _prose(body)
    first_chapter = re.search(r"(?m)^ {0,3}##[ \t]+", visible)
    end = first_chapter.start() if first_chapter else len(visible)
    # Use the mask to ignore examples; validate the surviving raw heading.
    # An entirely inline-code title is still a real H1 node name in STORM.
    prefix_lines = [raw for raw, masked in zip(body[:end].splitlines(), visible[:end].splitlines())
                    if masked.strip()]
    prefix = "\n".join(prefix_lines).strip()
    if prefix and not re.fullmatch(r"#[ \t]+[^\n]+", prefix):
        raise ValueError("报告在章节材料范围之外增加了前言正文")
    # STORM keeps node names outside content-reference accounting. A model
    # review may rename the root, but cannot license sources through its title.
    if prefix and validate_registry_citations(prefix, registry):
        raise ValueError("报告总标题不能代替正文增加来源引用")
    if first_chapter and re.search(r"(?m)^ {0,3}#[ \t]+", visible[first_chapter.start():]):
        raise ValueError("报告存在大纲之外的一级章节")
    if [title for title, _ in actual] != [r["title"] for r in runs]:
        raise ValueError("报告章节与已确认大纲不一致，存在漏章、重复或额外章节")
    for (_, body), run in zip(actual, runs):
        if not body:
            raise ValueError("报告存在空章节")
        used = validate_registry_citations(body, registry, run["provided_numbers"])
        if run["status"] != "completed" and used:
            raise ValueError("未完成章节不能被审稿改写为有来源结论")
        if run["status"] != "completed":
            original = report_sections(run["content"])
            if len(original) != 1 or body != original[0][1]:
                raise ValueError("审稿不能改写尚未完成章节的失败或证据不足说明")
        if run["status"] == "completed" and not used:
            raise ValueError("完成章节缺少提供来源的引用")


def validate_section_runs(runs, contexts, registry):
    """Validate persisted generation provenance; old snapshots may omit runs."""
    if not isinstance(runs, list):
        raise ValueError("section_runs must be a list")
    fields = {"section_id", "title", "query", "status", "provided_context_ids",
              "provided_numbers", "omitted_context_ids", "prompt", "raw_response",
              "content", "used_context_ids", "error"}
    ids, titles = set(), set()
    context_ids = {c.id for c in contexts}
    number_by_id = {cid: row["number"] for row in registry for cid in row["context_ids"]}
    for run in runs:
        if not isinstance(run, dict) or set(run) != fields:
            raise ValueError("Invalid section run fields")
        if type(run["section_id"]) is not int or run["section_id"] < 1 or run["section_id"] in ids:
            raise ValueError("Invalid or duplicate section id")
        ids.add(run["section_id"])
        for name in ("title", "query", "status", "prompt", "raw_response", "content", "error"):
            if not isinstance(run[name], str):
                raise ValueError("Section fields must be text")
        if not run["title"].strip() or run["title"] in titles:
            raise ValueError("Empty or duplicate section title")
        titles.add(run["title"])
        if run["status"] not in {"pending", "generating", "completed", "insufficient", "failed"}:
            raise ValueError("Invalid section status")
        for name in ("provided_context_ids", "omitted_context_ids", "used_context_ids"):
            values = run[name]
            if not isinstance(values, list) or any(not isinstance(v, str) for v in values) \
                    or len(values) != len(set(values)) or not set(values).issubset(context_ids):
                raise ValueError("Invalid section context ids")
        provided = set(run["provided_context_ids"])
        if not provided.issubset(number_by_id) or provided.intersection(run["omitted_context_ids"]):
            raise ValueError("Section supplied contexts are unregistered or also omitted")
        if not set(run["used_context_ids"]).issubset(provided):
            raise ValueError("Section used contexts were not supplied")
        expected = sorted({number_by_id[cid] for cid in provided})
        if not isinstance(run["provided_numbers"], list) or any(type(n) is not int for n in run["provided_numbers"]) or run["provided_numbers"] != expected:
            raise ValueError("Section source numbers do not match supplied contexts")
        if run["status"] == "completed":
            if not run["prompt"].strip() or not run["raw_response"].strip() \
                    or [title for title, _ in report_sections(run["content"])] != [run["title"]]:
                raise ValueError("Completed section lacks its input, response or matching heading")
            by_id = {c.id: c for c in contexts}
            material, _, _ = section_materials([by_id[cid] for cid in run["provided_context_ids"]], registry, 10**12)
            if material not in run["prompt"]:
                raise ValueError("Section prompt does not contain the supplied original material")
            used = validate_registry_citations(run["content"], registry, expected)
            actual_ids = {cid for cid in provided if number_by_id[cid] in used}
            if not used or actual_ids != set(run["used_context_ids"]):
                raise ValueError("Section used contexts do not match generated content")
        elif run["used_context_ids"]:
            raise ValueError("Unfinished section cannot have used contexts")


def report_outcome(runs):
    if not runs:
        return "insufficient"
    statuses = {run["status"] for run in runs}
    return "complete" if statuses == {"completed"} else "partial" if "completed" in statuses else "insufficient"
