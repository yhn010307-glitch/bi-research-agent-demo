"""Utility functions for BI_Agent."""

import re


def strip_thinking_tokens(text: str) -> str:
    """移除思考标记中的内容"""
    # 移除 <think>...</think> 标签内容
    pattern = re.compile(r"<think>.*?</think>", re.DOTALL)
    return pattern.sub("", text)


def format_sources(search_result: dict | None) -> str:
    """格式化搜索结果来源"""
    if not search_result or not search_result.get("results"):
        return "暂无来源"

    lines = []
    for idx, result in enumerate(search_result["results"], 1):
        title = result.get("title", "未标题")
        url = result.get("url", "")
        lines.append(f"[{idx}] {title}\n   {url}")

    return "\n".join(lines)
