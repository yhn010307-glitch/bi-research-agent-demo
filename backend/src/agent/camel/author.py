"""CAMEL Author 角色（Stage 11 — v2.0 沙箱蓝图）

功能：
- 加载 author.yaml Prompt（NeurIPS Author Response 规范）
- 调用真实 LLM（与 Reviewer 共用 _call_llm_real）
- tenacity 指数退避
- 按上游 Reviser 返回 JSON draft 字段，再交付完整 Markdown 报告
- 容错：LLM 调用失败时返回原 report（不动稿子，让上层处理）
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Optional

from src.agent.camel.prompt_loader import load_prompt  # noqa: E402
from src.agent.camel.tenacity_decorator import make_camel_retry_decorator  # noqa: E402
from src.agent.camel.reviewer import _call_llm_real  # noqa: E402

logger = logging.getLogger(__name__)


# =============================================================================
# 1. 格式化审稿意见为 Author 可读字符串
# =============================================================================

def _format_reviewer_feedback(reviewer_output) -> str:
    """把 ReviewerOutput 对象序列化为 Author 友好的字符串"""
    if reviewer_output is None:
        return "（沙箱 stub 阶段：无审稿意见）"

    lines = [
        f"## 审稿评分",
        f"- 结构完整性 (Structure): {reviewer_output.structure_score}/5",
        f"- 逻辑严谨性 (Logic): {reviewer_output.logic_score}/5",
        f"- 引用准确性 (Citation): {reviewer_output.citation_score}/5",
        f"- 总分 (Total): {reviewer_output.total_score}",
        f"- 审稿结论 (Verdict): {reviewer_output.verdict}",
        f"- 建议 (Recommendation): {reviewer_output.recommendation}",
        "",
    ]

    if reviewer_output.issues:
        lines.append(f"## 审稿问题（{len(reviewer_output.issues)} 条）")
        for idx, issue in enumerate(reviewer_output.issues, 1):
            lines.append(
                f"{idx}. **[{issue.type}]** {issue.location}\n"
                f"   - 问题: {issue.description}\n"
                f"   - 建议: {issue.suggestion}"
            )
    else:
        lines.append("## 审稿问题")
        lines.append("（无问题，审稿通过）")

    return "\n".join(lines)


# =============================================================================
# 2. 上游 Reviser 的完整 draft 返回合同
# =============================================================================

def _parse_revised_draft(raw: str) -> str:
    """Take the complete draft, as upstream ReviserAgent.run does.

    The local interface remains Markdown text; code fences inside that text
    belong to the report and must never be interpreted as an output wrapper.
    """
    from src.agent.llm_gateway import LLMResponseError, parse_json_response
    revision = parse_json_response(raw, required_keys=("draft",))
    draft = revision["draft"]
    if not isinstance(draft, str) or not draft.strip():
        raise LLMResponseError("Author draft must be non-empty Markdown text")
    return draft.strip()


# =============================================================================
# 3. Author 主类
# =============================================================================

class Author:
    """CAMEL Author 角色（真 LLM 版）"""

    def __init__(self, config=None):
        self.config = config
        self._attempt_metadata: dict[str, int] = {}
        self._last_attempts = self._last_retries = 0
        self._last_duration_ms = None
        self._call_llm = lambda messages, config: _call_llm_real(
            messages, config, attempt_metadata=self._attempt_metadata)

    def revise(
        self,
        report: str,
        reviewer_output,
        citation_groundtruth: str = "",
    ) -> str:
        """根据审稿意见修订报告

        Args:
            report: 当前报告（Markdown）
            reviewer_output: ReviewerOutput 对象
            citation_groundtruth: 真实引用清单字符串

        Returns:
            修订后的报告（Markdown）
            失败时返回原 report（不丢稿，触发上层兜底）
        """
        self._attempt_metadata.clear()
        self._last_attempts = self._last_retries = 0
        self._last_duration_ms = None
        # 1. 加载 Prompt
        try:
            template = load_prompt("author")
        except Exception as e:
            logger.error(f"[Author] 加载 author.yaml 失败: {e}")
            return report  # 返回原报告，触发兜底

        # 2. 填占位符
        feedback_str = _format_reviewer_feedback(reviewer_output)
        prompt = template.format(
            report_content=report,
            reviewer_feedback=feedback_str,
            citation_groundtruth=citation_groundtruth or "（沙箱 stub 阶段：无引用清单约束）",
        )

        # 3. 调 LLM（tenacity 护体）
        messages = [{"role": "user", "content": prompt}]
        started = time.monotonic()
        try:
            raw, usage = self._call_llm(messages, self.config)
            logger.info(
                f"[Author] LLM 调用成功: in={usage.get('input_tokens', 0)}, "
                f"out={usage.get('output_tokens', 0)}"
            )
        except Exception as e:
            logger.error(f"[Author] LLM 调用彻底失败: {e}")
            return report  # 返回原报告，触发上层兜底
        finally:
            self._last_attempts = self._attempt_metadata.get("attempts", 0)
            self._last_retries = self._attempt_metadata.get("retries", 0)
            if self._last_attempts:
                self._last_duration_ms = max(0, int((time.monotonic() - started) * 1000))

        # Upstream multi_agents/agents/reviser.py returns the entire draft
        # field. Malformed structured output preserves the previous version.
        try:
            return _parse_revised_draft(raw)
        except ValueError:
            logger.warning("[Author] Invalid draft response; preserving previous report")
            return report


# =============================================================================
# 4. 自检入口
# =============================================================================

if __name__ == "__main__":
    import os
    if not os.getenv("DASHSCOPE_API_KEY"):
        print("⚠️ 未设置 DASHSCOPE_API_KEY，无法调真 LLM")
        sys.exit(0)

    from reviewer import Reviewer, ReviewerOutput, ReviewerIssue

    sample_report = """# Lecanemab 临床疗效综述

## 引言
阿尔茨海默病 Aβ 清除单抗 Lecanemab 在 III 期 Clarity AD 试验中显著延缓 CDR-SB 下降 27% [1]。

## 结果
但 ARIA-E 影像学异常发生率达 12.6% [2]。
"""

    print("=== Author 真 LLM 自检 ===\n")
    # 1. 先用 Reviewer 评
    reviewer = Reviewer()
    reviewer_output = reviewer.evaluate(
        report=sample_report,
        topic="Lecanemab 矛盾分析",
        extractions=[
            {
                "citations": {
                    1: {"title": "van Dyck CH. NEJM 2023.", "excerpt": "Clarity AD"},
                    2: {"title": "Salloway S. Nat Med 2022.", "excerpt": "ARIA-E"},
                }
            }
        ],
    )
    print(f"Reviewer 评分: {reviewer_output.total_score}, verdict={reviewer_output.verdict}\n")

    # 2. Author 修订
    author = Author()
    revised = author.revise(
        report=sample_report,
        reviewer_output=reviewer_output,
        citation_groundtruth="[1] van Dyck CH. NEJM 2023.\n[2] Salloway S. Nat Med 2022.",
    )
    print(f"原始报告长度: {len(sample_report)}")
    print(f"修订后长度: {len(revised)}")
    print(f"\n修订后前 500 字符:\n{revised[:500]}")
