"""CAMEL Reviewer 角色（Stage 11 — v2.0 沙箱蓝图）

功能：
- 加载 reviewer.yaml Prompt（NeurIPS 1-5 分标准）
- 调用真实 LLM（OpenAIClient 或 dashscope Generation）
- 三级 JSON 容错（架构师 #R1 Q4）：
    L1: Pydantic/dataclass 直接解析
    L2: 重试 1 次（user_msg 末尾追加 schema 警告）
    L3: 正则提取 JSON 块
    L4: 彻底失败 → 返回安全默认值（0 分 + FAIL）
- tenacity 指数退避（架构师 #R2 反馈）
- 注入 citation_groundtruth 防止幻觉（架构师 #R1 Q2）

调用入口：Reviewer.evaluate(report, topic, extractions) → ReviewerOutput
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# 沙箱 stub 友好：不强依赖 src.agent.__init__
from src.agent.camel.prompt_loader import load_prompt  # noqa: E402
from src.agent.camel.tenacity_decorator import make_camel_retry_decorator  # noqa: E402

logger = logging.getLogger(__name__)


# =============================================================================
# 1. Reviewer Output 数据结构
# =============================================================================

@dataclass
class ReviewerIssue:
    type: str
    location: str
    description: str
    suggestion: str

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "location": self.location,
            "description": self.description,
            "suggestion": self.suggestion,
        }


@dataclass
class ReviewerOutput:
    structure_score: int | None
    logic_score: int | None
    citation_score: int | None
    verdict: str
    recommendation: str
    issues: list[ReviewerIssue] = field(default_factory=list)
    review_status: str = "success"

    @property
    def total_score(self) -> float | None:
        if any(score is None for score in (self.structure_score, self.logic_score, self.citation_score)):
            return None
        return round((self.structure_score + self.logic_score + self.citation_score) / 3, 2)

    def to_dict(self) -> dict:
        return {
            "structure_score": self.structure_score,
            "logic_score": self.logic_score,
            "citation_score": self.citation_score,
            "total_score": self.total_score,
            "issues": [i.to_dict() for i in self.issues],
            "verdict": self.verdict,
            "recommendation": self.recommendation,
            "review_status": self.review_status,
        }


# =============================================================================
# 2. 真实 LLM 调用（3 级 fallback：openai SDK → OpenAIClient → dashscope）
# =============================================================================

_DASHSCOPE_OPENAI_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def _call_llm_real(messages: list[dict], config=None,
                   *, attempt_metadata: dict[str, int] | None = None) -> tuple[str, dict]:
    """Use the same bounded provider and usage callback as the researcher."""
    from src.agent.config import Configuration
    from src.agent.llm_gateway import build_gateway
    gateway = None
    try:
        gateway = build_gateway(config or Configuration.from_env())
        return gateway.call(messages)
    finally:
        if attempt_metadata is not None:
            attempts = getattr(gateway, "attempts", 0)
            attempt_metadata.update(attempts=attempts, retries=max(0, attempts - 1))


# =============================================================================
# 3. 三级 JSON 容错
# =============================================================================

def _parse_reviewer_output_l1(raw: str) -> Optional[ReviewerOutput]:
    """L1: 直接 JSON 解析（response_format 或格式正确时）"""
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return _dict_to_reviewer_output(data)
    except (json.JSONDecodeError, ValueError, TypeError) as e:
        logger.debug(f"[L1] JSON parse failed: {e}")
        return None


def _parse_reviewer_output_l3(raw: str) -> Optional[ReviewerOutput]:
    """L3: 正则提取 JSON 块（LLM 在 JSON 外包了 ```json...``` 标记或加了解释）"""
    if not raw:
        return None
    from src.agent.llm_gateway import parse_json_response, LLMResponseError
    try:
        return _dict_to_reviewer_output(parse_json_response(raw))
    except LLMResponseError:
        return None


def _dict_to_reviewer_output(data: dict) -> Optional[ReviewerOutput]:
    """dict → ReviewerOutput（防御性，字段缺失用默认值）"""
    if not isinstance(data, dict):
        return None
    score_keys = ("structure_score", "logic_score", "citation_score")
    if any(type(data.get(key)) is not int or not 1 <= data[key] <= 5 for key in score_keys):
        return None
    if data.get("verdict") not in ("PASS", "FAIL"):
        return None
    if not isinstance(data.get("issues", []), list):
        return None

    issues = []
    for issue_data in data.get("issues", []):
        if isinstance(issue_data, dict):
            issues.append(
                ReviewerIssue(
                    type=str(issue_data.get("type", "unknown")),
                    location=str(issue_data.get("location", "")),
                    description=str(issue_data.get("description", "")),
                    suggestion=str(issue_data.get("suggestion", "")),
                )
            )

    return ReviewerOutput(
        structure_score=_clamp_int(data.get("structure_score", 3), 1, 5),
        logic_score=_clamp_int(data.get("logic_score", 3), 1, 5),
        citation_score=_clamp_int(data.get("citation_score", 3), 1, 5),
        verdict=str(data.get("verdict", "FAIL")).upper(),
        recommendation=str(data.get("recommendation", "REVISE")).upper(),
        issues=issues,
    )


def _clamp_int(value, lo: int, hi: int) -> int:
    """把任意值钳制在 [lo, hi] 区间"""
    try:
        v = int(value)
        return max(lo, min(hi, v))
    except (ValueError, TypeError):
        return lo


def _safe_default_reviewer_output() -> ReviewerOutput:
    """L4 兜底：返回安全默认值（保守 FAIL）"""
    return ReviewerOutput(
        structure_score=None,
        logic_score=None,
        citation_score=None,
        verdict="UNKNOWN",
        recommendation="STOP",
        review_status="failed",
        issues=[
            ReviewerIssue(
                type="system",
                location="Reviewer pipeline",
                description="Reviewer JSON 解析彻底失败，触发 L4 兜底",
                suggestion="人工 spot check 报告",
            )
        ],
    )


# =============================================================================
# 4. 引用清单构造（防幻觉）
# =============================================================================

def extract_report_citations(report: str) -> list[int]:
    """从报告正文中正则提取所有 [N] 引用编号"""
    if not report:
        return []
    return sorted(set(int(m) for m in re.findall(r"\[(\d+)\]", report)))


def build_citation_groundtruth(extractions: Optional[list[dict]] = None) -> str:
    """从 extractions 构造"真实引用清单"（注入 Reviewer prompt）

    Args:
        extractions: 列表元素是 dict，含 'citations' 字段
                     形如 [{"citations": {1: {"title": "...", "excerpt": "..."}, 2: {...}}}]

    Returns:
        格式化字符串，注入到 YAML prompt 的 {citation_groundtruth} 占位符
    """
    if not extractions:
        return "（沙箱 stub 阶段：暂无真实引用清单，Reviewer 将仅基于报告正文评审）"

    lines = []
    for ext in extractions:
        for cite_id, source in (ext.get("citations") or {}).items():
            title = source.get("title", "")[:100] if isinstance(source, dict) else ""
            excerpt = source.get("excerpt", "")[:200] if isinstance(source, dict) else ""
            lines.append(f"[{cite_id}] {title}\n   摘要: {excerpt}")
    return "\n".join(lines) if lines else "（extractions 解析失败，无引用清单）"


# =============================================================================
# 5. Reviewer 主类
# =============================================================================

class Reviewer:
    """CAMEL Reviewer 角色（真 LLM 版）"""

    def __init__(self, config=None):
        self.config = config
        self._attempt_metadata: dict[str, int] = {}
        self._last_attempts = self._last_retries = 0
        self._last_duration_ms = None
        self._call_llm = lambda messages, config: _call_llm_real(
            messages, config, attempt_metadata=self._attempt_metadata)

    def evaluate(
        self,
        report: str,
        topic: str,
        extractions: Optional[list[dict]] = None,
    ) -> ReviewerOutput:
        """评审报告，返回 ReviewerOutput

        Args:
            report: 待评审报告（Markdown）
            topic: 研究主题
            extractions: Step 3 真实抽取（含引用）

        Returns:
            ReviewerOutput（含 3 维分数 + verdict + issues）
        """
        self._attempt_metadata.clear()
        self._last_attempts = self._last_retries = 0
        self._last_duration_ms = None
        # 1. 构造引用清单 + 提取报告中引用
        citation_groundtruth = build_citation_groundtruth(extractions)
        report_citations = extract_report_citations(report)

        # 2. 加载 Prompt
        try:
            template = load_prompt("reviewer")
        except Exception as e:
            logger.error(f"[Reviewer] 加载 reviewer.yaml 失败: {e}")
            return _safe_default_reviewer_output()

        # 3. 填占位符
        prompt = template.format(
            topic=topic,
            report_content=report,
            report_citations=report_citations,
            citation_groundtruth=citation_groundtruth,
        )

        # 4. 调 LLM（tenacity 护体）
        messages = [{"role": "user", "content": prompt}]
        started = time.monotonic()
        try:
            raw, usage = self._call_llm(messages, self.config)
            logger.info(
                f"[Reviewer] LLM 调用成功: in={usage.get('input_tokens', 0)}, "
                f"out={usage.get('output_tokens', 0)}"
            )
        except Exception as e:
            logger.error(f"[Reviewer] LLM 调用彻底失败: {e}")
            return _safe_default_reviewer_output()
        finally:
            self._last_attempts = self._attempt_metadata.get("attempts", 0)
            self._last_retries = self._attempt_metadata.get("retries", 0)
            if self._last_attempts:
                self._last_duration_ms = max(0, int((time.monotonic() - started) * 1000))

        # 5. 三级 JSON 容错
        result = _parse_reviewer_output_l1(raw)
        if result is not None:
            return result

        # L1 失败 → L3 正则提取
        result = _parse_reviewer_output_l3(raw)
        if result is not None:
            logger.warning("[Reviewer] L1 失败，L3 正则提取成功")
            return result

        # L1 + L3 都失败 → L4 兜底
        logger.error(f"[Reviewer] JSON 解析彻底失败（L1+L3），raw 前 200 字符: {raw[:200]}")
        return _safe_default_reviewer_output()


# =============================================================================
# 6. 自检入口
# =============================================================================

if __name__ == "__main__":
    import os
    if not os.getenv("DASHSCOPE_API_KEY"):
        print("⚠️ 未设置 DASHSCOPE_API_KEY，无法调真 LLM")
        print("设置环境变量后重跑：set DASHSCOPE_API_KEY=sk-xxx")
        sys.exit(0)

    sample_report = """# Lecanemab 临床疗效综述

## 引言
阿尔茨海默病 Aβ 清除单抗 Lecanemab 在 III 期 Clarity AD 试验中显著延缓 CDR-SB 下降 27% [1]。

## 结果
但 ARIA-E 影像学异常发生率达 12.6% [2]。

## 讨论
认知延缓的统计学意义与 ARIA 致命风险存在矛盾 [99]（幻觉引用）。
"""

    print("=== Reviewer 真 LLM 自检 ===\n")
    reviewer = Reviewer()
    result = reviewer.evaluate(
        report=sample_report,
        topic="阿尔茨海默病 Aβ 清除单抗 Lecanemab 矛盾分析",
        extractions=[
            {
                "citations": {
                    1: {"title": "van Dyck CH. N Engl J Med. 2023.", "excerpt": "Clarity AD 主要结果"},
                    2: {"title": "Salloway S. Nat Med. 2022.", "excerpt": "ARIA-E 发生率"},
                }
            }
        ],
    )

    print(f"score: {result.total_score}")
    print(f"verdict: {result.verdict}")
    print(f"issues: {len(result.issues)}")
    for issue in result.issues:
        print(f"  - [{issue.type}] {issue.location}: {issue.description}")
