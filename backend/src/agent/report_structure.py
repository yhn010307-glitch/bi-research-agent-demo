"""Product Markdown chapter/status validation; no research or model calls.

Format helpers retain MIT attribution to historical STORM adaptations.
"""
import re
from src.agent.citation_registry import strip_reference_section, validate_registry_citations, _prose

def report_sections(report):
    """Top-level chapter parser, ignoring headings inside fenced examples."""
    (sections, title, lines) = ([], None, [])
    body = strip_reference_section(report)
    for (line, visible) in zip(body.splitlines(), _prose(body).splitlines()):
        match = re.match('^ {0,3}##[ \\t]+(.+?)\\s*#*\\s*$', visible)
        if match:
            if title is not None:
                sections.append((title, '\n'.join(lines).strip()))
            title = re.match('^ {0,3}##[ \\t]+(.+?)\\s*#*\\s*$', line)[1].strip()
            lines = []
        elif title is not None:
            lines.append(line)
    if title is not None:
        sections.append((title, '\n'.join(lines).strip()))
    return sections


def project_report_outline(report, outline):
    """Read-only UI projection; headings never determine report acceptance.

    Standard GPT writing returns a whole report without comparing a planned
    heading list. Product navigation keeps that text intact, including prefaces
    and reports with no H2 headings. Section IDs, rather than titles, identify
    repeated headings.
    """
    from src.db.models import Section
    body = strip_reference_section(report)
    heading = re.search(r"(?m)^ {0,3}#[ \t]+(.+)$", _prose(body))
    if heading:
        outline.title = re.match(r"^ {0,3}#[ \t]+(.+)$",
            body[heading.start():heading.end()])[1].strip()
    outline.sections = [Section(id=index, order=index, title=title,
        content=f"## {title}\n\n{content}", status="completed")
        for index, (title, content) in enumerate(report_sections(report), 1)]
    return outline

def validate_section_report(report, runs, registry):
    """Reject missing/duplicate/extra chapters and cross-chapter source leakage."""
    if not runs:
        return
    actual = report_sections(report)
    body = strip_reference_section(report)
    visible = _prose(body)
    first_chapter = re.search('(?m)^ {0,3}##[ \\t]+', visible)
    end = first_chapter.start() if first_chapter else len(visible)
    prefix_lines = [raw for (raw, masked) in zip(body[:end].splitlines(), visible[:end].splitlines()) if masked.strip()]
    prefix = '\n'.join(prefix_lines).strip()
    if prefix and (not re.fullmatch('#[ \\t]+[^\\n]+', prefix)):
        raise ValueError('报告在章节材料范围之外增加了前言正文')
    if prefix and validate_registry_citations(prefix, registry):
        raise ValueError('报告总标题不能代替正文增加来源引用')
    if first_chapter and re.search('(?m)^ {0,3}#[ \\t]+', visible[first_chapter.start():]):
        raise ValueError('报告存在大纲之外的一级章节')
    if [title for (title, _) in actual] != [r['title'] for r in runs]:
        raise ValueError('报告章节与已确认大纲不一致，存在漏章、重复或额外章节')
    for ((_, body), run) in zip(actual, runs):
        if not body:
            raise ValueError('报告存在空章节')
        used = validate_registry_citations(body, registry, run['provided_numbers'])
        if run['status'] != 'completed' and used:
            raise ValueError('未完成章节不能被审稿改写为有来源结论')
        if run['status'] != 'completed':
            original = report_sections(run['content'])
            if len(original) != 1 or body != original[0][1]:
                raise ValueError('审稿不能改写尚未完成章节的失败或证据不足说明')
        if run['status'] == 'completed' and (not used):
            raise ValueError('完成章节缺少提供来源的引用')

def report_outcome(runs, *, report="", has_context=False):
    """Execution outcome, not a factual-quality acceptance score."""
    if not runs:
        return 'complete' if has_context and report.strip() else 'insufficient'
    statuses = {run['status'] for run in runs}
    return 'complete' if statuses == {'completed'} else 'partial' if 'completed' in statuses else 'insufficient'
