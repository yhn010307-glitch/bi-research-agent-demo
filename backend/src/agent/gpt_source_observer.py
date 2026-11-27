"""Non-blocking source-identity observations for native GPT reports.

This is a BI provenance adapter, not a factuality grader or a report rewriter.
URLs, DOI and filenames identify documents; they never prove which passage
supports a claim. Native bibliography numbers belong to the report itself.
Historical stable-number validation remains in citation_registry unchanged.
"""
from __future__ import annotations

import html
import ntpath
import re
from urllib.parse import unquote, urlsplit, urlunsplit

from src.agent.citation_registry import _prose, _REFERENCE_HEADING, _inline_destination


POLICY = "gpt_native_v1"
_TARGET = re.compile(r"(?:https?://|evidence://|file://|www\.)[^\s<>\"'`]+", re.I)
_DOI = re.compile(r"(?:doi\s*:\s*)?10\.\d{4,9}/[^\s<>\"'`]+", re.I)
_FILE = re.compile(r"(?:[A-Za-z]:[\\/])?[^\s<>\"'`()\[\]]+\.(?:pdf|docx?|txt|md|html?)(?:\b)", re.I)
_NUMBER = re.compile(r"\[(\d+(?:\s*[-,，]\s*\d+)*)\]")
_REFERENCE_TITLE = re.compile(r"^ {0,3}(?:参考文献|参考资料|引用文献|references|bibliography|sources)\s*[:：]?\s*$", re.I)
_SETEXT_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")


def native_source_identifier(page):
    """Use the actual Source identifier, without synthesizing a web URL."""
    return str(page.get("url") or page.get("source") or
               (f"evidence://{page['evidence_id']}" if page.get("evidence_id") else ""))


def _clean(value):
    value = html.unescape(str(value)).strip().strip("<>\"'")
    value = re.sub(r"\\([()\[\]])", r"\1", value)
    value = value.rstrip(".,;:!?，。；：！？")
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1]
    return value


def _key(value):
    value = _clean(value)
    if not value:
        return ""
    if value.lower().startswith("www."):
        value = "https://" + value
    doi = re.fullmatch(r"(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)?(10\.\d{4,9}/.+)", value, re.I)
    if doi:
        return "doi:" + unquote(doi[1]).casefold()
    if value.lower().startswith("evidence://"):
        return "evidence:" + unquote(value[len("evidence://"):])
    if value.lower().startswith(("http://", "https://")):
        try:
            parsed = urlsplit(value)
            if not parsed.hostname or parsed.username is not None or parsed.password is not None:
                return ""
            return "url:" + urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(),
                parsed.path.rstrip("/"), parsed.query, parsed.fragment))
        except ValueError:
            return ""
    if value.lower().startswith("file://"):
        value = unquote(value[7:]).lstrip("/")
    if "\\" in value or "/" in value:
        return "path:" + value.replace("\\", "/").casefold()
    return "name:" + value.casefold()


def _identities(registry):
    aliases, evidence, documents = {}, {}, {}
    for row in registry:
        number, lit = row["number"], row["literature"]
        values = list(row.get("native_sources", []))
        values.extend(value for value in (lit.get("url"), lit.get("doi")) if value)
        source_identity = tuple(row["source_key"])
        # Paper IDs are local to their corpus. In the absence of a global DOI,
        # do not merge sources merely because a filename or paper ID matches.
        namespace = lit.get("corpus_version") or source_identity[0]
        identity = (_key(lit["doi"]) if lit.get("doi") else
                    "paper:" + repr((namespace, lit["paper_id"])) if lit.get("paper_id") else
                    "source:" + repr(source_identity))
        documents[number] = identity
        for value in values:
            key = _key(value)
            if key:
                aliases.setdefault(key, set()).add(number)
            if key.startswith("path:"):
                aliases.setdefault(_key(ntpath.basename(_clean(value))), set()).add(number)
        eid = lit.get("evidence_id")
        if eid:
            evidence.setdefault(str(eid), set()).add(number)
            for value in (str(eid), "evidence://" + str(eid)):
                aliases.setdefault(_key(value), set()).add(number)
    return aliases, evidence, documents


def _tokens(text, evidence_ids=()):
    """Extract observable identity targets; malformed targets remain records."""
    prose, spans, output = _prose(text), [], []
    definitions = {}
    for match in re.finditer(r"(?m)^ {0,3}\[([^\]\n]+)\]:\s*(<[^>]+>|\S+)[^\n]*", prose):
        definitions[match[1].casefold()] = _clean(match[2])
        spans.append(match.span())
    def covered(start, end):
        return any(start < stop and end > begin for begin, stop in spans)
    for match in re.finditer(r"(?<!!)\[([^\]\n]*)\]\(", prose):
        if covered(*match.span()):
            continue
        try:
            target, end = _inline_destination(prose, match.end() - 1)
        except ValueError:
            end = prose.find("\n", match.end())
            end = len(prose) if end < 0 else end
            output.append((text[match.start():end], prose[match.end():end], "malformed"))
        else:
            if not target.startswith("#"):
                output.append((text[match.start():end], target, "target"))
        spans.append((match.start(), end))
    for match in re.finditer(r"(?<!!)\[([^\]\n]+)\]\[([^\]\n]*)\]", prose):
        if not covered(*match.span()):
            label = (match[2] or match[1]).casefold()
            output.append((match[0], definitions.get(label, label), "target"))
            spans.append(match.span())
    for match in re.finditer(r"<a\b[^>]*\bhref\s*=\s*([\"'])(.*?)\1[^>]*>(.*?)</a\s*>", prose, re.I):
        if not covered(*match.span()):
            if not match[2].startswith("#"):
                output.append((match[0], match[2], "target"))
            spans.append(match.span())
    for pattern in (_TARGET, _DOI, _FILE):
        for match in pattern.finditer(prose):
            if not covered(*match.span()):
                output.append((match[0], match[0], "target"))
                spans.append(match.span())
    for eid in sorted(evidence_ids, key=lambda value: (-len(value), value)):
        for match in re.finditer(r"(?<![\w])" + re.escape(eid) + r"(?![\w])", prose):
            if not covered(*match.span()):
                output.append((match[0], eid, "evidence"))
                spans.append(match.span())
    for match in _NUMBER.finditer(prose):
        if covered(*match.span()):
            continue
        nums = []
        for group in re.split(r"[,，]", match[1]):
            parts = [int(value) for value in group.split("-")]
            if len(parts) == 2 and 0 <= parts[1] - parts[0] <= 1000:
                nums.extend(range(parts[0], parts[1] + 1))
            elif len(parts) == 1:
                nums.extend(parts)
            else:
                output.append((match[0], match[1], "malformed"))
        output.extend((match[0], str(number), "number") for number in nums)
    return output, definitions


def observe_report_sources(report, registry):
    """Observe identities without changing text or rejecting unresolved cites."""
    if not isinstance(report, str):
        raise ValueError("Report must be text")
    registry = list(registry)
    rows = {row["number"]: row for row in registry}
    aliases, evidence, documents = _identities(registry)
    body, bibliography, offset = report, "", 0
    lines = _prose(report).splitlines(keepends=True)
    for index, line in enumerate(lines):
        title = line.rstrip("\r\n")
        heading_length = len(line) if _REFERENCE_HEADING.fullmatch(title) else 0
        if (not heading_length and _REFERENCE_TITLE.fullmatch(title) and index + 1 < len(lines)
                and _SETEXT_UNDERLINE.fullmatch(lines[index + 1].rstrip("\r\n"))):
            heading_length = len(line) + len(lines[index + 1])
        if heading_length:
            body, bibliography = report[:offset], report[offset + heading_length:]
            break
        offset += len(line)
    bibliography_aliases, label, lines = {}, None, []
    def remember():
        if label is not None:
            bibliography_aliases.setdefault(label, []).extend(
                target for _, target, kind in _tokens("\n".join(lines), evidence)[0]
                if kind in {"target", "evidence"})
    for line in bibliography.splitlines():
        match = re.match(r"^\s*(?:[-*]\s*)?(?:\[(\d+)\]|(\d+)[.)])\s+(.+)", line)
        if match:
            remember()
            label, lines = match[1] or match[2], [match[3]]
        elif label is not None:
            lines.append(line)
    remember()
    tokens, definitions = _tokens(body, evidence)
    # Markdown link definitions can live below a bibliography heading.
    definitions.update(_tokens(report, evidence)[1])
    items, used = [], []
    for raw, target, kind in tokens:
        targets = bibliography_aliases.get(target, [definitions[target]] if target in definitions else []) if kind == "number" else [target]
        numbers, explicit, unresolved = set(), False, False
        malformed = kind == "malformed"
        for value in targets:
            key = _key(value)
            if not key:
                malformed = True
            matches = aliases.get(key, set())
            eid = _clean(value)
            if eid.lower().startswith("evidence://"):
                eid = unquote(eid[len("evidence://"):])
            is_evidence = eid in evidence
            if is_evidence:
                matches = evidence[eid]
                explicit = True
            if not matches:
                unresolved = True
            numbers.update(matches)
        doc_ids = {documents[number] for number in numbers}
        # An evidence identifier shared across corpora is ambiguous even if its
        # associated publications happen to share the same DOI.
        evidence_keys = {tuple(rows[number]["source_key"]) for number in numbers}
        status = ("malformed" if malformed else "unknown" if not numbers else
                  "ambiguous" if unresolved or len(doc_ids) > 1 or (explicit and len(evidence_keys) > 1) else "matched")
        level = "evidence" if explicit and status == "matched" else "document" if numbers else "unknown"
        cids = list(dict.fromkeys(cid for number in sorted(numbers) for cid in rows[number]["context_ids"]))
        if level == "evidence":
            used.extend(cids)
        items.append({"raw": raw, "target": "; ".join(targets) if targets else target,
            "status": status, "level": level, "candidate_numbers": sorted(numbers),
            "candidate_context_ids": cids})
    return {"policy": POLICY, "support_checked": False, "items": items,
            "used_context_ids": list(dict.fromkeys(used))}
