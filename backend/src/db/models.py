"""Data models used by the BI_Agent research workflow."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import operator
from typing_extensions import Annotated


@dataclass(kw_only=True)
class IntentAnalysis:
    """用户意图分析结果"""
    topic: str = field(default=None)  # 研究主题
    entities: List[str] = field(default_factory=list)  # 识别的实体（疾病、药物、脑区等）
    time_range: Optional[str] = field(default=None)  # 时间范围
    research_type: Optional[str] = field(default=None)  # 研究类型
    keywords: List[str] = field(default_factory=list)  # 关键词


@dataclass(kw_only=True)
class TripleExtraction:
    """三维信息抽取结果 (PICO框架)"""
    background: Optional[str] = field(default=None)  # 研究背景
    methods: Optional[str] = field(default=None)  # 研究方法
    results: Optional[str] = field(default=None)  # 研究结果


@dataclass(kw_only=True)
class Literature:
    """单篇文献"""
    id: str = field(default=None)  # 文献ID
    title: str = field(default=None)  # 标题
    author: Optional[str] = field(default=None)  # 作者（格式：姓, 名. 或 姓, 名., ...）
    year: Optional[str] = field(default=None)  # 出版年份
    journal: Optional[str] = field(default=None)  # 期刊名称
    volume: Optional[str] = field(default=None)  # 卷号
    issue: Optional[str] = field(default=None)  # 期号
    pages: Optional[str] = field(default=None)  # 页码
    doi: Optional[str] = field(default=None)  # DOI
    source: Optional[str] = field(default=None)  # 来源（网站名/数据库名）
    url: Optional[str] = field(default=None)  # URL
    abstract: Optional[str] = field(default=None)  # Legacy alias for selected original excerpts
    raw_content: Optional[str] = field(default=None)
    extraction: Optional[TripleExtraction] = field(default=None)  # 三维抽取结果
    source_type: str = field(default="rag")  # rag / web
    score: Optional[float] = field(default=None)  # Retrieval score; unknown stays unknown
    score_kind: Optional[str] = field(default=None)
    evidence_context_ids: List[str] = field(default_factory=list)
    evidence_id: Optional[str] = field(default=None)
    paper_id: Optional[str] = field(default=None)
    pdf_page_start: Optional[int] = field(default=None)
    pdf_page_end: Optional[int] = field(default=None)
    section_title: Optional[str] = field(default=None)
    corpus_version: Optional[str] = field(default=None)
    evidence_citation: Optional[str] = field(default=None)

    def to_reference_string(self) -> str:
        """生成参考文献条目字符串（GB/T 7714 / APA 格式）"""
        parts = []

        # 作者（若无则标注）
        if self.author and self.author.strip():
            parts.append(self.author.strip())
        elif self.title and len(self.title) < 60:
            # 无作者时用标题代替（网页资源常见情况）
            parts.append(f"[网页资源] {self.title}")
        else:
            parts.append("[作者未知]")

        # 年份
        if self.year:
            parts.append(f"({self.year}).")
        else:
            parts.append("(n.d.).")

        # 标题
        if self.title:
            parts.append(f"{self.title}.")

        # 来源
        if self.journal:
            source_str = self.journal
            if self.volume:
                source_str += f", {self.volume}"
                if self.issue:
                    source_str += f"({self.issue})"
            if self.pages:
                source_str += f", {self.pages}"
            parts.append(source_str + ".")
        elif self.url:
            source_label = self.source or "网络资源"
            parts.append(f"[EB/OL]. {source_label}.")
            parts.append(f"{self.url}")
        else:
            parts.append("[来源未知].")

        # DOI（独立行）
        if self.doi:
            parts.append(f"DOI: {self.doi}")

        # RAG evidence keeps its deterministic PDF locator all the way to the
        # report/reference layer.  Publication pages and PDF pages are distinct.
        if self.pdf_page_start is not None:
            page_text = str(self.pdf_page_start)
            if self.pdf_page_end not in (None, self.pdf_page_start):
                page_text += f"-{self.pdf_page_end}"
            parts.append(f"PDF页: {page_text}.")
        if self.section_title:
            parts.append(f"章节: {self.section_title}.")
        if self.evidence_id:
            parts.append(f"证据ID: {self.evidence_id}.")

        result = " ".join(parts)
        return result


@dataclass(kw_only=True)
class TodoItem:
    """待办任务项"""
    id: int
    title: str
    intent: str
    query: str
    status: str = field(default="pending")  # pending, executing, completed, failed
    summary: Optional[str] = field(default=None)
    sources_summary: Optional[str] = field(default=None)
    literatures: List[Literature] = field(default_factory=list)  # 相关文献
    evidence_context_ids: List[str] = field(default_factory=list)


@dataclass(kw_only=True)
class Section:
    """报告章节"""
    id: int
    title: str
    description: Optional[str] = field(default=None)  # 章节描述
    order: int  # 排序
    content: Optional[str] = field(default=None)  # 章节内容
    status: str = field(default="pending")  # pending, generating, completed


@dataclass(kw_only=True)
class Outline:
    """综述大纲"""
    title: str  # 报告标题
    sections: List[Section] = field(default_factory=list)


@dataclass(kw_only=True)
class SummaryState:
    """研究状态"""
    research_topic: str = field(default=None)  # 研究主题
    intent_analysis: Optional[IntentAnalysis] = field(default=None)  # 意图分析
    literatures: Annotated[list, operator.add] = field(default_factory=list)  # 收集的文献
    todo_items: Annotated[list, operator.add] = field(default_factory=list)  # TODO列表
    outline: Optional[Outline] = field(default=None)  # 大纲
    structured_report: Optional[str] = field(default=None)  # 结构化报告
    report_markdown: Optional[str] = field(default=None)  # Markdown报告


@dataclass(kw_only=True)
class SummaryStateInput:
    """输入状态"""
    research_topic: str = field(default=None)


@dataclass(kw_only=True)
class SummaryStateOutput:
    """输出状态"""
    running_summary: Optional[str] = field(default=None)
    report_markdown: Optional[str] = field(default=None)
    todo_items: List[TodoItem] = field(default_factory=list)
    outline: Optional[Outline] = field(default=None)
