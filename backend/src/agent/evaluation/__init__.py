"""LLM Judge 离线评估模块（Stage 15 v2.0）

模块入口：暴露 LLMJudge 主类与 JudgeOutput 数据结构

典型用法：
    from src.agent.evaluation.llm_judge import LLMJudge, JudgeOutput
    judge = LLMJudge()
    result = judge.judge(report="...", topic="...", citation_groundtruth="...")
"""
from .llm_judge import LLMJudge, JudgeOutput, _safe_default_judge_output

__all__ = ["LLMJudge", "JudgeOutput", "_safe_default_judge_output"]
__version__ = "2.0.0"
