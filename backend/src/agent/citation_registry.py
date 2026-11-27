"""Ground citations in registered sources, adapted from PaperQA2 57e89f7.

Upstream PQASession.populate_formatted_answers_and_bib_from_raw_answer maps
context IDs to source metadata and builds the bibliography from used contexts.
BI_Agent retains its existing numeric citations and stable source numbers;
unknown citations fail explicitly instead of being silently removed. This
module checks source registration, not whether a source supports a sentence.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from src.db.models import Literature


_REFERENCE_HEADING = re.compile(
    r"^ {0,3}#{1,6}\s*(?:参考文献|参考资料|引用文献|references|bibliography|sources)\s*[:：]?\s*#*\s*$",
    re.IGNORECASE,
)
_FENCE = re.compile(r"^ {0,3}(?:>\s*)?(`{3,}|~{3,})")
_INLINE_BLOCK_BOUNDARY = re.compile(r"^[ \t]*\r?$|^ {0,3}#{1,6}(?:[ \t]+|(?=\r?$))", re.MULTILINE)
_BRACKETS = re.compile(r"\[([^\[\]]*)\]")
_NUMERIC_GROUP = re.compile(r"\d+(?:\s*[-,，]\s*\d+)*")
_URL = re.compile(r"\b(?:[a-zA-Z][a-zA-Z0-9+.-]*://|www\.)[^\s<>`\"']+")
_REFERENCE_LABEL = r"(?:(?!\n[ \t]*\n)(?:\\.|[^\[\]])){1,999}"
_REFERENCE_DEFINITION = re.compile(
    r"(?m)^ {0,3}\[(" + _REFERENCE_LABEL + r")\]:[ \t]*(?:\n[ \t]*)?"
    r"(?:<([^>\n]+)>|([^\s]+))[^\r\n]*"
)


def _prose(text: str) -> str:
    """Mask Markdown code without moving positions used by heading detection."""
    if not isinstance(text, str):
        raise ValueError("报告必须为文本")
    output, fence_char, fence_length = [], "", 0
    for line in text.splitlines(keepends=True):
        match = _FENCE.match(line)
        if fence_char:
            output.append(re.sub(r"[^\r\n]", " ", line))
            if match and match[1][0] == fence_char and len(match[1]) >= fence_length:
                remainder = line[match.end():].strip()
                if not remainder:
                    fence_char, fence_length = "", 0
        elif match and not (match[1][0] == "`" and "`" in line[match.end():]):
            fence_char, fence_length = match[1][0], len(match[1])
            output.append(re.sub(r"[^\r\n]", " ", line))
        else:
            output.append(line)
    masked = "".join(output)
    masked = re.sub(r"<(code|pre)\b[^>]*>[\s\S]*?</\1>",
                    lambda match: re.sub(r"[^\r\n]", " ", match[0]), masked, flags=re.IGNORECASE)
    # A closing run must have the same number of backticks as its opener.
    position = 0
    while position < len(masked):
        opener = re.search(r"`+", masked[position:])
        if not opener:
            break
        start, end = position + opener.start(), position + opener.end()
        run = masked[start:end]
        # STORM parses chapter headings as structural nodes before their body.
        # Inline spans can wrap within a paragraph, but cannot consume a later
        # heading or cross a blank paragraph after an unmatched model backtick.
        boundary = _INLINE_BLOCK_BOUNDARY.search(masked, end)
        limit = boundary.start() if boundary else len(masked)
        closer = re.search(r"(?<!`)" + re.escape(run) + r"(?!`)", masked[end:limit])
        if closer:
            close_end = end + closer.end()
            masked = masked[:start] + re.sub(r"[^\r\n]", " ", masked[start:close_end]) + masked[close_end:]
            position = close_end
        else:
            position = end
    return masked


def strip_reference_section(report: str) -> str:
    """Discard a model-written bibliography; metadata will rebuild it."""
    offset = 0
    for line in _prose(report).splitlines(keepends=True):
        if _REFERENCE_HEADING.fullmatch(line.rstrip("\r\n")):
            return report[:offset].strip()
        offset += len(line)
    return report.strip()


def _numeric_candidate(value: str) -> bool:
    if not re.search(r"\d", value):
        return False
    if re.fullmatch(r"[\d\s,，;；:：.。\-–—~～/|&+()]+", value):
        return True
    return bool(re.match(r"\s*[+-]?\d+(?:\s*[,，;；\-–—~～/|&+]|\s+\d|\s+(?:and|to|through)\b|[至到和及])",
                         value, re.IGNORECASE))


def _decode_destination(value: str) -> str:
    # Markdown decodes character entities and punctuation escapes in targets.
    return unescape(re.sub(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\]\\^_`{|}~])", r"\1", value)).strip()


def _reference_label(value: str) -> str:
    return " ".join(_decode_destination(value).split()).casefold()


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    chars = list(text)
    for start, end in spans:
        chars[start:end] = [char if char in "\r\n" else " " for char in text[start:end]]
    return "".join(chars)


def _inline_destination(text: str, start: int) -> tuple[str, int]:
    """Read a Markdown destination, including balanced parentheses and titles."""
    position = start + 1
    while position < len(text) and text[position].isspace():
        position += 1
    begin = position
    if position < len(text) and text[position] == "<":
        end = text.find(">", position + 1)
        if end < 0 or "\n" in text[position:end]:
            raise ValueError("引用链接格式无效")
        destination, position = text[position + 1:end], end + 1
    else:
        depth = 0
        while position < len(text):
            char = text[position]
            if char == "\\" and position + 1 < len(text):
                position += 2
                continue
            if char == "(":
                depth += 1
            elif char == ")":
                if not depth:
                    break
                depth -= 1
            elif char.isspace() and not depth:
                break
            position += 1
        destination = text[begin:position]
    # A title is optional, but a closing ')' is mandatory. Do not let an
    # unrecognised destination silently evade source validation.
    tail = re.match(r"\s*(?:(?:\"[^\"]*\"|'[^']*'|\([^)]*\))\s*)?\)", text[position:])
    if tail is None:
        raise ValueError("引用链接格式无效")
    return destination, position + tail.end()


class _HTMLCitationLinks(HTMLParser):
    """Collect anchors rendered by the existing Markdown/HTML presentation."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.current: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            target = dict(attrs).get("href")
            if target is not None:
                self.current = target, []

    def handle_data(self, data):
        if self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.links.append(("".join(self.current[1]), self.current[0]))
            self.current = None


def _link_parts(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Resolve displayed link labels to targets without a new Markdown dependency.

    Numeric citations remain a local adaptation. Reference definitions are
    metadata for links, not displayed citation numbers or used sources.
    """
    prose = _prose(text)
    definitions, spans = {}, []
    for match in _REFERENCE_DEFINITION.finditer(prose):
        definitions.setdefault(_reference_label(match[1]), match[2] or match[3])
        spans.append(match.span())
    scan = _mask_spans(prose, spans)
    # Container-specific Markdown definitions (for example in a blockquote)
    # are outside this small adapter. Reject them rather than treating their
    # URLs as unrelated plain links and losing the numeric label binding.
    for definition in re.finditer(r"\[(" + _REFERENCE_LABEL + r")\]:", scan):
        if not _is_escaped(scan, definition.start()):
            raise ValueError("引用定义格式不受支持，请使用普通引用定义或行内链接")
    links: list[tuple[str, str]] = []
    stack, position = [], 0
    while position < len(scan):
        char = scan[position]
        if _is_escaped(scan, position):
            position += 1
            continue
        if char == "[":
            stack.append(position)
        elif char == "]" and stack:
            begin = stack.pop()
            # Code masking preserves offsets. A real link's displayed label
            # must retain its original markup for numeric identity validation;
            # masking `1` here would turn it into an unrelated plain URL.
            label = text[begin + 1:position]
            image = begin > 0 and scan[begin - 1] == "!"
            next_position = position + 1
            if next_position < len(scan) and scan[next_position] == "(":
                target, end = _inline_destination(scan, next_position)
                links.append(("" if image else label, target))
                spans.append((next_position, end))
                position = end
                continue
            # Full/collapsed reference links may separate their two labels
            # with whitespace. An unresolved label is ordinary visible text.
            separator = re.match(r"[ \t]*(?:\n[ \t]*)?", scan[next_position:])
            reference_start = next_position + separator.end()
            reference = re.match(r"\[((?:" + _REFERENCE_LABEL + r")?)\]", scan[reference_start:])
            key = _reference_label(reference[1] or label) if reference else _reference_label(label)
            if key in definitions:
                links.append(("" if image else label, definitions[key]))
                if reference:
                    end = reference_start + reference.end()
                    spans.append((next_position, end))
                    position = end
                    continue
        position += 1
    visible = _mask_spans(prose, spans)
    # CommonMark autolinks and raw HTML anchors can also carry source links.
    for match in re.finditer(r"<([^<>\s]+)>", visible):
        if re.match(r"(?:[A-Za-z][A-Za-z0-9+.-]*:|//|www\.)", match[1]):
            links.append(("", match[1]))
    parser = _HTMLCitationLinks()
    parser.feed(visible)
    if parser.current is not None:
        parser.links.append(("".join(parser.current[1]), parser.current[0]))
    links.extend(parser.links)
    return visible, links


def parse_citation_numbers(text: str) -> set[int]:
    """Expand valid numeric groups; reject malformed numeric references.

    Ordinary labels such as [Figure 2] are not numeric citations. References
    inside fenced/inline code and escaped brackets are literal examples.
    """
    prose, _ = _link_parts(text)
    # A bracket inside an HTTP URL belongs to that URL, not to a citation.
    prose = _URL.sub(lambda match: " " * len(match[0]), prose)
    # Encoded brackets can become visible citations after Markdown/HTML
    # rendering while evading the literal-ID registry below. Keep the local
    # numeric adapter strict instead of inventing a second renderer: unsupported
    # bracket entities must fail, including HTML's optional numeric semicolons.
    # Code and URL targets have already been masked; encoded digits stay valid.
    if re.search(r"&#(?:0*(?:91|93)(?![0-9])|[xX]0*5[bBdD](?![0-9a-fA-F]));?"
                 r"|&(?:lbrack|rbrack|lsqb|rsqb);", prose):
        raise ValueError("引用不支持实体编码的方括号，请使用 [1] 形式的登记编号")
    numbers: set[int] = set()
    for match in _BRACKETS.finditer(prose):
        if _is_escaped(prose, match.start()):
            continue
        if match.start() and prose[match.start() - 1] == "!":
            continue  # Numeric image alt text is not a reference number.
        value = match[1].strip()
        # The code/escape masks above still define literal examples. For a
        # real body bracket, presentation markup cannot hide its source ID.
        reader = _HTMLCitationLinks()
        reader.feed('<a href="#citation-number">' + value + '</a>')
        if len(reader.links) == 1:
            value = reader.links[0][0].strip()
        while True:
            plain = re.sub(r"(?<!\\)(\*\*|__|\*|_|~~)([\d\s,，\-\[\]]+)\1", r"\2", value)
            if plain == value:
                break
            value = plain
        if re.search(r"\bpqac-[A-Za-z0-9]+\b", value):
            raise ValueError("公开引用须使用登记数字编号，不能使用未转换的 Context ID")
        if not _numeric_candidate(value):
            continue
        if not _NUMERIC_GROUP.fullmatch(value):
            raise ValueError(f"数字引用格式无效: [{value}]")
        for group in re.split(r"[,，]", value):
            bounds = [int(item.strip()) for item in group.split("-")]
            start, end = bounds[0], bounds[-1]
            if start < 1 or end < start:
                raise ValueError(f"数字引用范围无效: [{value}]")
            # Numeric ranges are a local display adaptation, absent upstream.
            # Bound expansion of untrusted generated text before allocating it.
            if end - start >= 10000:
                raise ValueError("数字引用范围过大")
            numbers.update(range(start, end + 1))
    unmatched = re.search(r"\[([^\[\]]*)$", prose)
    if unmatched and not _is_escaped(prose, unmatched.start()) and _numeric_candidate(unmatched[1].strip()):
        raise ValueError("数字引用缺少结束括号")
    return numbers


def _is_escaped(text: str, position: int) -> bool:
    end = position
    while position and text[position - 1] == "\\":
        position -= 1
    return (end - position) % 2 == 1


def _normalize_url(value: str) -> str:
    value = _decode_destination(value).strip("<>").rstrip(".,;:!?，。；：！？")
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1]
    while value.endswith("}") and value.count("}") > value.count("{"):
        value = value[:-1]
    value = value.rstrip(".,;:!?，。；：！？")
    if value.lower().startswith("www."):
        value = "https://" + value
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("引用链接必须为已登记的 HTTP/HTTPS 来源")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("引用链接不能包含身份信息")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"),
                       parsed.query, parsed.fragment))


def _source_links(text: str) -> tuple[list[tuple[str, str]], set[str]]:
    visible, links = _link_parts(text)
    normalized = []
    for label, destination in links:
        destination = _decode_destination(destination)
        if destination.startswith("#"):
            continue  # Navigation inside this article is not a source URL.
        normalized.append((label, _normalize_url(destination)))
    urls = {_normalize_url(match[0]) for match in _URL.finditer(visible)}
    urls.update(url for _, url in normalized)
    return normalized, urls


def parse_source_urls(text: str) -> set[str]:
    """Return normalized HTTP(S) source URLs; reject unresolved external targets.

    Used by legacy revision scope checks as well as the structured registry.
    Protocol-relative/relative/non-HTTP links are not registered source URLs;
    ordinary article anchors are allowed and excluded from this set.
    """
    return _source_links(text)[1]


def _source_urls(literature: Any) -> set[str]:
    urls = set()
    url = getattr(literature, "url", None)
    if url and str(url).lower().startswith(("http://", "https://")):
        urls.add(_normalize_url(str(url)))
    doi = getattr(literature, "doi", None)
    if doi:
        doi = str(doi).strip()
        urls.add(_normalize_url(doi if doi.lower().startswith(("http://", "https://"))
                                else "https://doi.org/" + doi))
    return urls


def _literature(value: Any) -> Any:
    if isinstance(value, Mapping):
        try:
            return Literature(**dict(value))
        except TypeError as exc:
            raise ValueError("来源元数据无效") from exc
    if not callable(getattr(value, "to_reference_string", None)):
        raise ValueError("来源元数据无效")
    return value


def _registry_entries(registry: Iterable[Mapping[str, Any]]) -> dict[int, Any]:
    entries = {}
    for row in registry:
        if not isinstance(row, Mapping):
            raise ValueError("引用登记表条目无效")
        number = row.get("number")
        if type(number) is not int or number < 1 or number in entries:
            raise ValueError("引用登记表编号无效或重复")
        entries[number] = _literature(row.get("literature"))
    return entries


def _validate(report: str, entries: Mapping[int, Any], allowed_numbers) -> set[int]:
    allowed = set(entries) if allowed_numbers is None else set(allowed_numbers)
    if any(type(number) is not int or number < 1 for number in allowed) or not allowed.issubset(entries):
        raise ValueError("当次允许引用的编号未在来源登记表中")
    body = strip_reference_section(report)
    links, urls = _source_links(body)
    normalized_links = []
    for label, target in links:
        if not label:
            normalized_links.append((label, target))
            continue
        # Follow the existing Context/source identity rule after presentation
        # formatting: **1**, `1`, <b>1</b> and &#49; all display the same ID.
        # Reuse the HTML label reader; do not introduce a second Markdown stack.
        reader = _HTMLCitationLinks()
        reader.feed('<a href="#citation-label">' + label + '</a>')
        if len(reader.links) != 1:
            raise ValueError("引用链接标签格式无效")
        original_label = label
        label = reader.links[0][0].strip()
        while True:
            plain = re.sub(r"(?<!\\)(\*\*|__|\*|_|~~|`+)([\d\s,，\-\[\]]+)\1", r"\2", label)
            if plain == label:
                break
            label = plain
        normalized_links.append((label, target))
        # Canonicalize a validation-only copy before numeric syntax checks.
        # Otherwise a supported display wrapper such as ~~1~~ is mistaken
        # for malformed numeric range syntax. The saved prose stays untouched.
        body = body.replace("[" + original_label + "]", "[" + label + "]")
    used = parse_citation_numbers(body)
    if not used.issubset(allowed):
        raise ValueError("报告包含未登记或本次未提供的引用编号")
    url_to_numbers: dict[str, set[int]] = {}
    for number in allowed:
        for url in _source_urls(entries[number]):
            url_to_numbers.setdefault(url, set()).add(number)
    # A displayed numeric link must resolve to the same registered source.
    # Explicit numbers also disambiguate evidence units sharing one DOI URL.
    for label, target in normalized_links:
        if not label:
            continue
        label_numbers = parse_citation_numbers(label if "[" in label else "[" + label + "]")
        if not label_numbers:
            continue
        target_numbers = url_to_numbers.get(target, set())
        if not label_numbers.issubset(target_numbers):
            raise ValueError("数字引用编号与链接来源不一致")
        used.update(label_numbers)
    explicit_numbers = set(used)
    for url in urls:
        matches = url_to_numbers.get(url, set())
        if not matches:
            raise ValueError("报告包含未登记或本次未提供的引用链接")
        if len(matches) > 1:
            matches &= explicit_numbers
            if not matches:
                raise ValueError("链接对应多个证据来源，请用登记编号明确引用")
        used.update(matches)
    return used


def validate_citations(report: str, literatures, allowed_numbers=None) -> set[int]:
    """Validate a complete ordered candidate list; never renumber a subset."""
    entries = {number: _literature(value) for number, value in enumerate(literatures, 1)}
    return _validate(report, entries, allowed_numbers)


def validate_registry_citations(report: str, reference_registry, allowed_numbers=None) -> set[int]:
    """Validate directly against persisted stable numbers, including gaps."""
    return _validate(report, _registry_entries(reference_registry), allowed_numbers)


def finalize_report(report: str, literatures, allowed_numbers=None) -> str:
    """Build only used entries from authoritative metadata, keeping numbers."""
    entries = {number: _literature(value) for number, value in enumerate(literatures, 1)}
    return _finalize(report, entries, allowed_numbers)


def _finalize(report: str, entries: Mapping[int, Any], allowed_numbers) -> str:
    body = strip_reference_section(report)
    if not body:
        raise ValueError("报告正文不能为空")
    used = _validate(body, entries, allowed_numbers)
    references = "\n".join(f"[{number}] {entries[number].to_reference_string()}" for number in sorted(used))
    return body + ("\n\n## 参考文献\n" + references if references else "")


def finalize_registry_report(report: str, reference_registry, allowed_numbers=None) -> str:
    """Rebuild a saved report using its original possibly sparse registry."""
    return _finalize(report, _registry_entries(reference_registry), allowed_numbers)


def used_context_ids(report: str, reference_registry) -> list[str]:
    """Map actually used stable source numbers to registered evidence IDs."""
    registry = list(reference_registry)
    used = validate_registry_citations(report, registry)
    rows = {row["number"]: row for row in registry}
    context_ids = []
    for number in sorted(used):
        row = rows[number]
        ids = row.get("context_ids")
        if (not isinstance(row.get("source_key"), (list, tuple)) or not row["source_key"]
                or not isinstance(ids, list) or not ids
                or any(not isinstance(value, str) or not value.strip() for value in ids)):
            raise ValueError("引用来源缺少登记的证据上下文 ID")
        context_ids.extend(ids)
    return list(dict.fromkeys(context_ids))
