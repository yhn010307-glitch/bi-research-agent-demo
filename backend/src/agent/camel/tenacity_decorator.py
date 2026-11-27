"""CAMEL 沙箱专用 tenacity 装饰器工厂（架构师 #R2 反馈：防 429/502/超时）

设计原则：
- 沙箱阶段"结构在，触发少"（架构师洞察）
- 指数退避 + 抖动，防雷鸣群（Thundering Herd）
- 统一工厂 make_retry_decorator，reviewer/author 共享
- 重试 3 次后抛原异常，触发 CAMEL 兜底返初稿
"""
from __future__ import annotations

import logging
from typing import Callable, TypeVar

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


# 可重试的异常类型（百炼平台 OpenAI 兼容接口 + dashscope 通用）
def _is_retryable_exception(exc: BaseException) -> bool:
    """判断异常是否可重试（防 429/502/超时）"""
    # 用 duck-typing 检查，避免 hard-import openai 包（项目未安装 openai SDK）
    type_name = type(exc).__name__.lower()
    msg = str(exc).lower()

    # 不可重试的（立即抛）
    fatal_patterns = ["invalid_api_key", "authentication", "unauthorized",
                      "bad request", "invalid parameter"]
    if any(p in msg for p in fatal_patterns):
        return False

    # 可重试的（429/502/超时/连接错误）
    retryable_types = [
        "apierror",          # openai.APIError
        "apitimeouterror",   # openai.APITimeoutError
        "apiconnectionerror",  # openai.APIConnectionError
        "ratelimiterror",    # openai.RateLimitError
        "timeout",           # 一般 timeout
        "connectionerror",   # requests.ConnectionError
        "httperror",         # HTTPError
    ]
    if any(t in type_name for t in retryable_types):
        return True

    # HTTP 状态码匹配
    if any(code in msg for code in ["429", "502", "503", "504", "timeout"]):
        return True

    return False


def make_retry_decorator(
    max_retries: int = 3,
    initial_wait: float = 1.0,
    max_wait: float = 10.0,
    jitter: float = 0.5,
) -> Callable:
    """构造 tenacity 指数退避 + 抖动装饰器（防百炼 429/502/超时）

    Args:
        max_retries: 最大重试次数（默认 3）
        initial_wait: 初始退避秒数（默认 1.0s）
        max_wait: 最大退避秒数（默认 10.0s）
        jitter: 抖动因子（0~1），防雷鸣群（默认 0.5）

    Returns:
        tenacity 装饰器

    Usage:
        _call_llm_with_retry = make_retry_decorator()(self._call_llm_raw)
        result = _call_llm_with_retry(prompt, ...)
    """
    return retry(
        # 指数退避 + 随机抖动（0.5 表示 50% 抖动）
        wait=wait_exponential_jitter(
            initial=initial_wait,
            max=max_wait,
            jitter=jitter,
        ),
        # 最多重试 max_retries 次
        stop=stop_after_attempt(max_retries),
        # 仅重试可恢复异常
        retry=retry_if_exception(_is_retryable_exception),
        # 重试前打日志
        before_sleep=before_sleep_log(logger, logging.WARNING),
        # 重试 3 次后抛出原异常（reraise=True），触发 CAMEL 兜底返初稿
        reraise=True,
    )


# 便捷预设
def make_camel_retry_decorator(config=None) -> Callable:
    """CAMEL 专用 tenacity 装饰器（按 config 字段读取）

    Args:
        config: Configuration 实例（含 camel_max_retries / initial_wait / max_wait / jitter 字段）

    Returns:
        tenacity 装饰器
    """
    if config is None:
        return make_retry_decorator()

    return make_retry_decorator(
        max_retries=getattr(config, "camel_max_retries", 3),
        initial_wait=getattr(config, "camel_retry_initial_wait", 1.0),
        max_wait=getattr(config, "camel_retry_max_wait", 10.0),
        jitter=getattr(config, "camel_retry_jitter", 0.5),
    )


# 防御性 import 测试（确保 tenacity 已安装）
if __name__ == "__main__":
    import time

    print("=== tenacity_decorator 自检 ===\n")
    print(f"tenacity 已加载 ✓")
    print(f"wait_exponential_jitter 已加载 ✓\n")

    # 制造一个会失败 2 次后成功的伪函数
    attempt_counter = {"n": 0}

    @make_retry_decorator(max_retries=3, initial_wait=0.1, max_wait=0.5)
    def flaky_call():
        attempt_counter["n"] += 1
        if attempt_counter["n"] < 3:
            raise ConnectionError(f"伪失败 (第 {attempt_counter['n']} 次)")
        return f"成功（第 {attempt_counter['n']} 次）"

    start = time.time()
    try:
        result = flaky_call()
        print(f"✓ 重试装饰器工作: {result} (耗时 {time.time() - start:.2f}s)")
    except Exception as e:
        print(f"✗ 重试装饰器失败: {e}")

    # 测试重试 3 次后彻底失败
    print("\n--- 重试 3 次后彻底失败测试 ---")
    @make_retry_decorator(max_retries=2, initial_wait=0.1, max_wait=0.3)
    def always_fail():
        raise ConnectionError("永久失败")

    start = time.time()
    try:
        always_fail()
        print("✗ 应该失败但没失败")
    except ConnectionError as e:
        print(f"✓ 重试耗尽后抛原异常: {e} (耗时 {time.time() - start:.2f}s)")
