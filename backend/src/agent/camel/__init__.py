"""CAMEL 双角色审稿循环（Stage 11 — v2.0 沙箱蓝图）

架构师裁决：沙箱 + 特性开关双轨制
- 任何 CAMEL 代码必须通过 config.enable_camel_review 开关
- 沙箱不做：防并发、防投毒、高可用、Token 限流、多模型投票
- 沙箱必做：Feature Flag、YAML 热重载、JSON 三级容错、上下文最小传递、Fallback 永远保留初稿
"""
from .prompt_loader import load_prompt, clear_cache

__all__ = ["load_prompt", "clear_cache"]
