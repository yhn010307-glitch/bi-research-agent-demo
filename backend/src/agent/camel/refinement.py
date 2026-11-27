"""CAMEL 沙箱 Refinement 流水线（v2.0 沙箱蓝图 + S11.沙箱-5+6 生产集成）

架构师裁决（v2.0 沙箱蓝图）：
- 沙箱 1 轮可跑通，3 轮锁死
- 收敛阈值 3.5（架构师 #R1 裁决 #4）
- 心跳透传（camel_progress / final_report / l4_fallback）
- 沙箱切片流强制落盘（路径 B）
- 上下文最小传递（每轮只传最新 issues + 最新稿 + 引用清单）
- Fallback 永远保留初稿（任何异常路径 final_report 不为空）

S11.沙箱-5+6 新增：
- SSE 事件改为前端标准命名（research.py 直接透传 useResearch.ts）
- 每轮 CAMEL 完成后直接写 DB（create_camel_review_trace）
- session_id / topic 注入（从 research.py 传入）
- _CAMEL_DIR 动态注入 sys.path 确保 src.db 可导入
"""
from __future__ import annotations

import json
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from typing import Any, Iterator, Optional

# 动态注入 sys.path，确保 src.db 可导入（沙箱脚本独立运行时不挂）
# DB 落盘（S11.沙箱-5+6 生产集成）- 延迟导入避免沙箱独立运行时挂掉
_HAS_DB = False
try:
    from src.db.database import create_camel_review_trace
    _HAS_DB = True
except ImportError:
    _HAS_DB = False

from src.agent.camel.prompt_loader import load_prompt  # noqa: E402
from src.agent.camel.reviewer import (  # noqa: E402
    Reviewer,
    ReviewerOutput,
    ReviewerIssue,
    extract_report_citations,
    build_citation_groundtruth,
)
from src.agent.camel.author import Author  # noqa: E402

logger = logging.getLogger(__name__)


# =============================================================================
# 1. 兼容性别名（让旧 stub 调用代码也能工作）
# =============================================================================

# Re-export 数据结构（reviewer.py 的主定义）
__all__ = [
    "ReviewerOutput",
    "ReviewerIssue",
    "build_citation_groundtruth",
    "extract_report_citations",
    "camel_round_1",
    "refine_with_camel_stream",
    "dump_sandbox_trace",
]


# =============================================================================
# 2. 引用清单（事实验证 / 幻觉阻击）— 从 reviewer.py re-export
# =============================================================================

# build_citation_groundtruth / extract_report_citations 已在 reviewer.py 定义
# 通过顶部 from reviewer import ... 直接使用


# =============================================================================
# 3. Reviewer / Author 实例（延迟初始化）
# =============================================================================

def _get_reviewer(config=None) -> Reviewer:
    """One component per request, as in GPTResearcher.__init__."""
    return Reviewer(config=config)


def _get_author(config=None) -> Author:
    return Author(config=config)


def _save_request_trace(session_id, topic, round_num, model, reviewer, judgment,
                        report_before, report_after, author=None, fallback_reason=None):
    """Persist metadata from the requests already made; never issue a request."""
    if not _HAS_DB or not session_id:
        return
    request_fields = {}
    for name, component in (("reviewer", reviewer), ("author", author)):
        attempted = getattr(component, "_last_attempts", 0) > 0
        request_fields.update({
            f"{name}_llm_model": model if attempted else None,
            f"{name}_duration_ms": getattr(component, "_last_duration_ms", None) if attempted else None,
            f"{name}_retries": getattr(component, "_last_retries", 0) if attempted else 0,
        })
    try:
        create_camel_review_trace(
            session_id=session_id, topic=topic, round_num=round_num,
            difficulty="", camel_mode="real_llm",
            reviewer_scores={"structure_score": judgment.structure_score,
                "logic_score": judgment.logic_score, "citation_score": judgment.citation_score,
                "total_score": judgment.total_score, "verdict": judgment.verdict},
            reviewer_issues=[issue.to_dict() for issue in judgment.issues],
            author_revision_len=len(report_after) if author is not None else None,
            author_revision_len_before=len(report_before) if author is not None else None,
            fallback_triggered=bool(fallback_reason), fallback_reason=fallback_reason,
            report_before=report_before, report_after=report_after, **request_fields)
    except Exception as exc:
        logger.warning(f"[CAMEL][DB] 落盘失败（不阻断主流程）: {exc}")


# =============================================================================
# 4. 沙箱切片流：dump_sandbox_trace（路径 B 强制）
# =============================================================================

def dump_sandbox_trace(
    topic: str,
    round_num: int,
    draft: str,
    reviewer_output: ReviewerOutput,
    base_dir: str | Path | None = None,
) -> Path:
    """沙箱专用：将 CAMEL 的中间状态落盘为 Markdown，方便肉眼 debug 学术逻辑

    Args:
        topic: 研究主题
        round_num: 轮次（1/2/3）
        draft: 当前 Author 修订稿
        reviewer_output: Reviewer 评审结果
        base_dir: 沙箱切片根目录（默认 backend/sandbox_traces/）

    Returns:
        落盘的 .md 文件路径
    """
    # 时间戳目录：sandbox_traces/20260617_203000/
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    trace_root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parents[3] / "sandbox_traces"
    log_dir = trace_root / f"{timestamp}_{uuid4().hex[:12]}"
    log_dir.mkdir(parents=True, exist_ok=True)

    file_path = log_dir / f"round_{round_num}_trace.md"

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(f"# CAMEL Sandbox Trace\n\n")
        f.write(f"- **Topic**: {topic}\n")
        f.write(f"- **Round**: {round_num}\n")
        f.write(f"- **Time**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"- **Mode**: real_llm (S11.沙箱-4) — tenacity 护体 + 三级 JSON 容错\n\n")
        f.write(f"---\n\n")

        f.write(f"## 1. Reviewer 评审结果\n\n")
        f.write(f"```json\n{json.dumps(reviewer_output.to_dict(), ensure_ascii=False, indent=2)}\n```\n\n")

        f.write(f"## 2. Author 当前修订稿（{len(draft)} 字符）\n\n")
        f.write(f"```markdown\n{draft}\n```\n\n")

        f.write(f"---\n\n")
        f.write(f"*Generated by CAMEL sandbox | {file_path.name}*\n")

    return file_path


# =============================================================================
# 5. CAMEL 1 轮循环（沙箱 stub 版）
# =============================================================================

def camel_round_1(
    report: str,
    topic: str,
    extractions: Optional[list[dict]] = None,
    quality_threshold: float = 3.5,
) -> dict:
    """CAMEL 单轮循环（沙箱 stub 版）

    流程：
    1. 构造引用清单 + 提取报告中引用
    2. Reviewer 评审（stub）
    3. 落盘 sandbox_traces/round_1_trace.md
    4. 收敛判断：total_score >= 3.5 且 verdict == PASS → 停止
    5. 否则 Author 修订（stub）

    Args:
        report: Step 5 初始报告
        topic: 研究主题
        extractions: Step 3 真实引用清单（沙箱 stub 阶段可为空）
        quality_threshold: 收敛阈值（架构师 #R1 裁决 #4 = 3.5）

    Returns:
        {
            "report": 修订后报告,
            "reviewer_output": ReviewerOutput,
            "trace_path": 切片 .md 路径,
            "converged": bool,  # 是否本轮通过
        }
    """
    # 1. 构造引用清单（沙箱 stub 阶段可为空）
    citation_groundtruth = build_citation_groundtruth(extractions)
    report_citations = extract_report_citations(report)

    # 2. Reviewer 评审（真 LLM 接入 S11.沙箱-4）
    reviewer = _get_reviewer(None)
    reviewer_output = reviewer.evaluate(
        report=report,
        topic=topic,
        extractions=extractions,
    )

    if getattr(reviewer_output, "review_status", "success") == "failed":
        return {"report": report, "reviewer_output": reviewer_output,
                "trace_path": None, "converged": False}

    # 3. 落盘切片流
    trace_path = dump_sandbox_trace(
        topic=topic,
        round_num=1,
        draft=report,  # 评审时作者还未修订
        reviewer_output=reviewer_output,
    )

    # 4. 收敛判断
    converged = (
        reviewer_output.total_score >= quality_threshold
        and reviewer_output.verdict == "PASS"
    )

    # 5. 如果未通过，Author 修订（真 LLM 接入 S11.沙箱-4）
    revised_report = report
    if not converged:
        author = _get_author(None)
        revised_report = author.revise(
            report=report,
            reviewer_output=reviewer_output,
            citation_groundtruth=citation_groundtruth,
        )
        # 兜底：如果 Author 返回的"修订稿"等于原报告（LLM 失败），不写 trace
        if revised_report != report:
            with open(trace_path, "a", encoding="utf-8") as f:
                f.write(f"\n\n## 3. Author 修订后稿件（{len(revised_report)} 字符）\n\n")
                f.write(f"```markdown\n{revised_report}\n```\n\n")
        else:
            with open(trace_path, "a", encoding="utf-8") as f:
                f.write(f"\n\n## 3. Author 修订后稿件（**LLM 失败，保留初稿**）\n\n")
                f.write(f"```\n[Author LLM call failed, fallback to initial draft]\n```\n\n")

    return {
        "report": revised_report,
        "reviewer_output": reviewer_output,
        "trace_path": trace_path,
        "converged": converged,
    }


# =============================================================================
# 6. 流式版本（生成器，yield 心跳 + camel_final + camel_fallback）
# =============================================================================

def refine_with_camel_stream(
    report: str,
    topic: str,
    extractions: Optional[list[dict]] = None,
    quality_threshold: float = 3.5,
    max_rounds: int = 3,
    session_id: Optional[str] = None,
    config=None,
) -> Iterator[dict[str, Any]]:
    """CAMEL 流式循环（生产集成版，S11.沙箱-5+6）

    改进：
    - SSE 事件改为前端标准命名（research.py 直接透传 useResearch.ts）
    - 每轮完成后直接写 DB（create_camel_review_trace）
    - session_id 注入：关联 CAMEL 追踪到真实会话
    - config 注入：用于获取 LLM 模型信息

    Yields（SSE 事件，兼容 useResearch.ts）：
        {"type": "camel_review_start", "round": N, "max_rounds": M}
        {"type": "camel_progress", "phase": "...", "round": N, "message": "..."}
        {"type": "camel_review_result", "round": N, "score": X, "verdict": "PASS/FAIL", "issue_count": N, "issues": [...]}
        {"type": "camel_revising", "round": N, "message": "..."}
        {"type": "camel_review_complete", "round": N, "revised": "...", "reviewer_verdict": "...", "reviewer_score": X}
        {"type": "final_report", "report": "..."}           ← 前端标准
        {"type": "l4_fallback", "reason": "...", "message": "..."}  ← 降级时
        {"type": "error", "detail": "..."}               ← 前端标准
    """
    current_report = report
    report_before = report  # 用于 diff
    round_judgment = None
    round_trace_path = None
    l4_triggered = False
    l4_reason = None
    camel_mode = "real_llm"

    # 获取 LLM 模型信息
    llm_model = "qwen-max"
    if config and hasattr(config, "llm_model_id"):
        llm_model = getattr(config, "llm_model_id", llm_model)

    try:
        for round_num in range(1, max_rounds + 1):
            reviewer = author = round_judgment = None
            # 1. 发送开始事件
            yield {
                "type": "camel_review_start",
                "round": round_num,
                "max_rounds": max_rounds,
            }

            # 2. Reviewer 审稿
            yield {
                "type": "camel_progress",
                "phase": "reviewing",
                "round": round_num,
                "max_rounds": max_rounds,
                "message": f"🔍 第 {round_num}/{max_rounds} 轮：AI 专家审稿中...",
            }

            reviewer = _get_reviewer(config)
            reviewer_output = reviewer.evaluate(
                report=current_report,
                topic=topic,
                extractions=extractions,
            )
            round_judgment = reviewer_output

            if getattr(reviewer_output, "review_status", "success") == "failed":
                l4_triggered = True
                l4_reason = "Reviewer did not return a valid evaluation"
                _save_request_trace(session_id, topic, round_num, llm_model, reviewer,
                    reviewer_output, report_before, current_report, fallback_reason=l4_reason)
                yield {"type": "l4_fallback", "reason": l4_reason,
                       "message": "评审失败，已保留当前报告"}
                break

            # 3. 发送 Reviewer 结果（前端标准事件）
            yield {
                "type": "camel_review_result",
                "round": round_num,
                "score": reviewer_output.total_score,
                "verdict": reviewer_output.verdict,
                "issue_count": len(reviewer_output.issues),
                "issues": [issue.to_dict() for issue in reviewer_output.issues],
            }

            # 4. 落盘沙箱切片（路径 B）
            trace_path = dump_sandbox_trace(
                topic=topic,
                round_num=round_num,
                draft=current_report,
                reviewer_output=reviewer_output,
            )
            round_trace_path = trace_path

            # 5. DB 落盘（S11.沙箱-5+6 核心：数据资产不丢失）
            _save_request_trace(session_id, topic, round_num, llm_model, reviewer,
                                reviewer_output, report_before, current_report)

            # 6. 收敛判断
            converged = (
                reviewer_output.total_score >= quality_threshold
                and reviewer_output.verdict == "PASS"
            )

            if converged:
                yield {
                    "type": "camel_progress",
                    "phase": "converged",
                    "round": round_num,
                    "message": f"✅ 审稿通过（{reviewer_output.total_score}/5.0 ≥ {quality_threshold}），无需修订",
                }
                yield {
                    "type": "camel_review_complete",
                    "round": round_num,
                    "revised": current_report,
                    "reviewer_verdict": reviewer_output.verdict,
                    "reviewer_score": reviewer_output.total_score,
                }
                break

            # 7. Author 修订
            yield {
                "type": "camel_revising",
                "round": round_num,
                "message": f"✏️ 第 {round_num} 轮：Author 正在根据审稿意见修订...",
            }

            citation_groundtruth = build_citation_groundtruth(extractions)
            author = _get_author(config)
            revised_report = author.revise(
                report=current_report,
                reviewer_output=reviewer_output,
                citation_groundtruth=citation_groundtruth,
            )
            _save_request_trace(session_id, topic, round_num, llm_model, reviewer,
                reviewer_output, current_report, revised_report or current_report, author=author,
                fallback_reason="Author LLM call failed" if not revised_report or revised_report == current_report else None)

            # 兜底：Author 返回空/失败 → 保留初稿
            if not revised_report or revised_report == current_report:
                logger.warning(f"[CAMEL] Author 修订失败（LLM 异常），保留初稿 | session={session_id}")
                yield {
                    "type": "l4_fallback",
                    "reason": "Author LLM 调用失败，保留初稿",
                    "message": "AI 修订暂时不可用，已使用审稿前版本",
                }
                l4_triggered = True
                l4_reason = "Author LLM call failed"
                # 仍发送 complete，但报告未变
                yield {
                    "type": "camel_review_complete",
                    "round": round_num,
                    "revised": current_report,
                    "reviewer_verdict": reviewer_output.verdict,
                    "reviewer_score": reviewer_output.total_score,
                }
                break

            # 8. 修订成功，更新报告
            prev_report = current_report
            current_report = revised_report

            yield {
                "type": "camel_review_complete",
                "round": round_num,
                "revised": revised_report,
                "reviewer_verdict": reviewer_output.verdict,
                "reviewer_score": reviewer_output.total_score,
            }

        # ===================================================================
        # 终态：yield final_report（前端标准事件）
        # ===================================================================
        yield {
            "type": "final_report",
            "report": current_report,
        }

    except Exception as e:
        # L4 灾难兜底：CAMEL 崩溃 → 永远保留初稿
        l4_triggered = True
        l4_reason = str(e)
        logger.error(f"[CAMEL][FATAL] pipeline crashed: {e} | session={session_id}")

        # DB 落盘（崩溃时也记一笔）
        if round_judgment is not None:
            _save_request_trace(session_id, topic, round_num, llm_model, reviewer,
                round_judgment, report_before, current_report, author=author,
                fallback_reason=f"CAMEL crashed: {e}")

        yield {
            "type": "l4_fallback",
            "reason": l4_reason,
            "message": "AI 深度审稿遇到异常，已使用初稿继续",
        }
        yield {
            "type": "final_report",
            "report": current_report,
        }


if __name__ == "__main__":
    # 沙箱自检：跑通 1 轮 stub
    sample_report = """# 阿尔茨海默病 Aβ 清除单抗研究进展

## 引言
阿尔茨海默病 (AD) 是最常见的神经退行性疾病，Aβ 沉积是其核心病理特征之一 [1]。

## 方法
本文综述了 2020-2025 年 Aβ 清除单抗（如 Lecanemab）的临床试验数据 [2]。

## 结果
Lecanemab 在 III 期 Clarity AD 试验中显著延缓 CDR-SB 评分下降（27% vs 安慰剂）[3]，
但 ARIA-E 影像学异常发生率达 12.6% [4]。

## 讨论
认知延缓的统计学意义与 ARIA 致命风险存在矛盾 [5]。

## 结论
Lecanemab 临床应用需权衡获益与风险。

## 参考文献
[1] Selkoe DJ. Physiol Rev. 2020.
[2] van Dyck CH. N Engl J Med. 2023.
[3] Swanson CJ. Alzheimer's Res Ther. 2021.
[4] Salloway S. Nat Med. 2022.
[5] 内部矛盾数据待澄清。
"""
    sample_topic = "阿尔茨海默病(AD) Aβ 清除单抗（如 Lecanemab）的临床疗效真实性"

    print("=== CAMEL 沙箱 1 轮 stub 测试 ===\n")
    print(f"Topic: {sample_topic}\n")
    print(f"Report 长度: {len(sample_report)} 字符\n")
    print("--- 流式输出 ---\n")

    for event in refine_with_camel_stream(
        report=sample_report,
        topic=sample_topic,
        quality_threshold=3.5,
        max_rounds=3,
    ):
        print(f"[{event.get('type')}] {event}")

    print("\n--- 单轮 result 模式 ---\n")
    result = camel_round_1(
        report=sample_report,
        topic=sample_topic,
        quality_threshold=3.5,
    )
    print(f"converged: {result['converged']}")
    print(f"score: {result['reviewer_output'].total_score}")
    print(f"verdict: {result['reviewer_output'].verdict}")
    print(f"issues: {len(result['reviewer_output'].issues)}")
    print(f"trace_path: {result['trace_path']}")
    print(f"\n报告前 300 字符:\n{result['report'][:300]}")
