"""LLM Judge 离线评估核心（Stage 15 v2.0 — 架构师 Round 4 冻结）

功能：
- 加载 judge_base.yaml 主版本（+ local / test 三层覆盖）
- 调用真实 LLM（qwen-max，温度 0.1）
- 三级 JSON 容错（沿用 CAMEL 模式）：
    L1: response_format 强约束 + 直接 JSON 解析
    L3: 仅解析完整的 Markdown JSON 代码块，不猜测截断字段
    L4: 彻底失败 → 返回安全默认值（全 3 分 + FAIL）
- 统一模型 gateway 负责有上限的重试与用量记录
- 输出 JudgeOutput dataclass（与 JudgeScoreDB 字段一一对应）

调用入口：LLMJudge.judge(report, topic, citation_groundtruth) → JudgeOutput
"""
from __future__ import annotations

import json
import logging
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional

# 沙箱 stub 友好：与 reviewer.py 同样的 sys.path 注入模式
_EVAL_DIR = Path(__file__).parent
from src.agent.camel.prompt_loader import load_prompt  # noqa: E402

logger = logging.getLogger(__name__)


# =============================================================================
# 1. Judge Output 数据结构（与 JudgeScoreDB 字段一一对应）
# =============================================================================

@dataclass
class JudgeOutput:
    """LLM Judge 评分结果（dataclass 版，与 ORM 字段对应）

    字段对应 PRD 方向 A v3.0：
    - correctness: 正确性（权重 0.25）
    - clarity: 清晰度（权重 0.20）
    - relevance: 相关性（权重 0.25）
    - completeness: 完整性（权重 0.15）
    - citation: 引用（权重 0.15）
    - weighted_total: 加权总分（阈值 3.5 → PASS）
    """
    correctness: int | None
    clarity: int | None
    relevance: int | None
    completeness: int | None
    citation: int | None
    weighted_total: float | None
    verdict: str               # "PASS" / "FAIL"
    issues: list[str] = field(default_factory=list)
    reasoning: str = ""

    # 元数据（不入 JudgeScoreDB，但用于日志/调试）
    judge_status: str = "success"  # success / retry / failed
    retry_count: int = 0
    prompt_version: str = ""       # yaml sha256 前 8 位

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def is_pass(self) -> bool:
        return self.judge_status != "failed" and self.verdict == "PASS"

    def is_quality_acceptable(self) -> bool:
        """PRD 方向 A：及格线 = weighted_total >= 3.5"""
        return self.judge_status != "failed" and self.weighted_total is not None and self.weighted_total >= 3.5


# =============================================================================
# 2. 真实 LLM 调用（复用 reviewer.py 的三级 fallback 模式）
# =============================================================================

_DASHSCOPE_OPENAI_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
_DEFAULT_MODEL = "qwen-max"
_DEFAULT_TEMPERATURE = 0.1
_MAX_TOKENS = 1024


def _call_llm_real(messages: list[dict], model_id: str, temperature: float, config=None,
                   *, attempt_metadata: dict[str, int] | None = None) -> tuple[str, dict]:
    """Use the shared provider rather than nested fallback/retry stacks."""
    from src.agent.config import Configuration
    from src.agent.llm_gateway import build_gateway
    config = config or Configuration.from_env()
    selected = config.model_copy(update={"llm_model_id": model_id})
    gateway = build_gateway(selected)
    try:
        return gateway.call(messages, temperature=temperature,
                            max_tokens=_MAX_TOKENS,
                            response_format={"type": "json_object"})
    finally:
        if attempt_metadata is not None:
            # The gateway is the only retry owner. Read completed/started
            # attempts even when it raises; never infer retries from a limit.
            attempt_metadata["retry_count"] = max(0, gateway.attempts - 1)


# =============================================================================
# 3. 三级 JSON 容错（沿用 CAMEL 的 L1/L3/L4 模式，新增 L2 重试）
# =============================================================================

def _clamp_int(value, lo: int, hi: int) -> int:
    """把任意值钳制在 [lo, hi] 区间"""
    try:
        v = int(value)
        return max(lo, min(hi, v))
    except (ValueError, TypeError):
        return lo


def _parse_judge_output_l1(raw: str) -> Optional[JudgeOutput]:
    """L1: 直接 JSON 解析（response_format 强约束已开启，理论 99% 成功）"""
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
        return _dict_to_judge_output(data)
    except (json.JSONDecodeError, ValueError) as e:
        logger.debug(f"[L1] JSON parse failed: {e}")
        return None


def _parse_judge_output_l3(raw: str) -> Optional[JudgeOutput]:
    """Accept a complete fenced JSON object, never partial scores."""
    if not raw:
        return None

    from src.agent.llm_gateway import parse_json_response, LLMResponseError
    try:
        return _dict_to_judge_output(parse_json_response(raw))
    except LLMResponseError:
        return None


def _dict_to_judge_output(data: dict) -> Optional[JudgeOutput]:
    """Validate all five existing score fields before creating a score."""
    if not isinstance(data, dict):
        return None
    score_keys = ("correctness", "clarity", "relevance", "completeness", "citation")
    if any(type(data.get(key)) is not int or not 1 <= data[key] <= 5 for key in score_keys):
        return None

    correctness = _clamp_int(data.get("correctness"), 1, 5)
    clarity = _clamp_int(data.get("clarity"), 1, 5)
    relevance = _clamp_int(data.get("relevance"), 1, 5)
    completeness = _clamp_int(data.get("completeness"), 1, 5)
    citation = _clamp_int(data.get("citation"), 1, 5)

    # PRD 方向 A v3.0 权重（与 YAML 配置完全一致）
    weighted_total = round(
        correctness * 0.25
        + clarity * 0.20
        + relevance * 0.25
        + completeness * 0.15
        + citation * 0.15,
        2
    )

    # 权威 verdict 由 Python 侧根据 weighted_total 阈值计算
    # LLM 返回的 verdict 仅供参考（verdict_raw），Python 不信任它
    verdict = "PASS" if weighted_total >= 3.5 else "FAIL"

    issues_raw = data.get("issues", [])
    if isinstance(issues_raw, list):
        issues = [str(i)[:50] for i in issues_raw[:5]]
    else:
        issues = []

    return JudgeOutput(
        correctness=correctness,
        clarity=clarity,
        relevance=relevance,
        completeness=completeness,
        citation=citation,
        weighted_total=weighted_total,
        verdict=verdict,
        issues=issues,
        reasoning=str(data.get("reasoning", ""))[:80],
    )


def _safe_default_judge_output(retry_count: int = 0) -> JudgeOutput:
    """A failed request is an unknown evaluation, never an invented score."""
    return JudgeOutput(
        correctness=None,
        clarity=None,
        relevance=None,
        completeness=None,
        citation=None,
        weighted_total=None,
        verdict="UNKNOWN",
        issues=["system: JSON 解析彻底失败，触发 L4 兜底"],
        reasoning="评估未完成，没有可用评分",
        judge_status="failed",
        retry_count=retry_count,
    )


# =============================================================================
# 4. Prompt 版本标识（sha256 前 8 位，用于 JudgeScoreDB.prompt_version 字段）
# =============================================================================

def _compute_prompt_version() -> str:
    """计算当前加载的 prompt 文件的 sha256 前 8 位"""
    import hashlib
    yaml_path = _EVAL_DIR / "judge_prompts" / "judge_base.yaml"
    if not yaml_path.exists():
        return "unknown"
    try:
        content = yaml_path.read_bytes()
        return hashlib.sha256(content).hexdigest()[:8]
    except Exception:
        return "error"


# =============================================================================
# 5. Judge 主类
# =============================================================================

class LLMJudge:
    """LLM Judge 离线评估主类（Stage 15 v2.0）"""

    def __init__(self, config=None, model_id: Optional[str] = None, temperature: Optional[float] = None):
        """初始化 Judge

        Args:
            config: Configuration 实例（可选，从 config 读 model_id / temperature）
            model_id: 强制指定模型（默认 qwen-max）
            temperature: 强制指定温度（默认 0.1）
        """
        if config is None:
            from src.agent.config import Configuration
            config = Configuration.from_env()
        self.config = config
        # Like upstream call_model(model=task.model), use the configured
        # provider's model unless the caller explicitly selects a judge model.
        self.model_id = (model_id or getattr(config, "llm_judge_model_id", None)
                         or getattr(config, "llm_model_id", _DEFAULT_MODEL))
        self.temperature = (temperature if temperature is not None else
                            getattr(config, "llm_judge_temperature", _DEFAULT_TEMPERATURE))

        # The gateway owns retries, so no outer retry multiplies provider calls.
        self._attempt_metadata: dict[str, int] = {}
        self._call_llm_with_retry = lambda messages, model_id, temperature: _call_llm_real(
            messages, model_id, temperature, self.config, attempt_metadata=self._attempt_metadata)

        self.prompt_version = _compute_prompt_version()

    def judge(
        self,
        report: str,
        topic: str,
        citation_groundtruth: str = "",
    ) -> JudgeOutput:
        """评估报告，返回 JudgeOutput

        Args:
            report: 待评估报告（Markdown）
            topic: 研究主题
            citation_groundtruth: 候选文献池（用于引用核查，可选）

        Returns:
            JudgeOutput（含 3 维分数 + weighted_total + verdict + issues + reasoning）
        """
        self._attempt_metadata.clear()
        # 1. 加载 Prompt（含三层覆盖：local > test > base）
        try:
            template = load_prompt("judge_base", subdir="evaluation")
        except Exception as e:
            logger.error(f"[Judge] 加载 judge_base.yaml 失败: {e}")
            return _safe_default_judge_output()

        # 2. 填占位符
        try:
            prompt = template.format(
                topic=topic or "（未提供主题）",
                report=report or "（空报告）",
                citation_groundtruth=citation_groundtruth or "（未提供候选文献池）",
            )
        except KeyError as e:
            logger.error(f"[Judge] Prompt 占位符缺失: {e}")
            return _safe_default_judge_output()

        # 3. 调 LLM（tenacity 护体）
        messages = [{"role": "user", "content": prompt}]
        raw = ""
        usage = {}
        try:
            raw, usage = self._call_llm_with_retry(messages, self.model_id, self.temperature)
            logger.info(
                f"[Judge] LLM 调用成功: in={usage.get('input_tokens', 0)}, "
                f"out={usage.get('output_tokens', 0)}"
            )
        except Exception as e:
            logger.error(f"[Judge] LLM 调用彻底失败: {e}")
            output = _safe_default_judge_output(
                retry_count=self._attempt_metadata.get("retry_count", 0))
            output.prompt_version = self.prompt_version
            return output

        # 4. 三级 JSON 容错
        result = _parse_judge_output_l1(raw)
        if result is not None:
            result.retry_count = self._attempt_metadata.get("retry_count", 0)
            result.prompt_version = self.prompt_version
            return result

        # L1 失败 → L3 正则提取
        result = _parse_judge_output_l3(raw)
        if result is not None:
            logger.warning("[Judge] L1 失败，L3 正则提取成功")
            result.judge_status = "retry"
            result.retry_count = self._attempt_metadata.get("retry_count", 0)
            result.prompt_version = self.prompt_version
            return result

        # L1 + L3 都失败 → L4 兜底
        logger.error(f"[Judge] JSON 解析彻底失败（L1+L3），raw 前 200 字符: {raw[:200]}")
        output = _safe_default_judge_output(
            retry_count=self._attempt_metadata.get("retry_count", 0))
        output.prompt_version = self.prompt_version
        return output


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

    print("=== LLM Judge 真 LLM 自检 ===\n")
    judge = LLMJudge()
    print(f"模型: {judge.model_id}, 温度: {judge.temperature}")
    print(f"Prompt 版本: {judge.prompt_version}\n")

    result = judge.judge(
        report=sample_report,
        topic="阿尔茨海默病 Aβ 清除单抗 Lecanemab 矛盾分析",
        citation_groundtruth="[1] van Dyck CH. N Engl J Med. 2023.\n[2] Salloway S. Nat Med. 2022.",
    )

    print(f"correctness:  {result.correctness}")
    print(f"clarity:      {result.clarity}")
    print(f"relevance:    {result.relevance}")
    print(f"completeness: {result.completeness}")
    print(f"citation:     {result.citation}")
    print(f"weighted_total: {result.weighted_total}")
    print(f"verdict:     {result.verdict}")
    print(f"issues:      {result.issues}")
    print(f"reasoning:   {result.reasoning}")
    print(f"status:      {result.judge_status}")
    print(f"is_pass:     {result.is_pass}")
    print(f"is_quality_acceptable: {result.is_quality_acceptable()}")
    print(f"prompt_version: {result.prompt_version}")
