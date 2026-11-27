"""工具函数模块."""

from __future__ import annotations

import asyncio
import functools
import logging
import time
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class RetryableError(Exception):
    """可重试的错误（临时性错误）"""
    pass


class NonRetryableError(Exception):
    """不可重试的错误（永久性错误）"""
    pass


def is_retryable_error(exception: Exception) -> bool:
    """判断错误是否可重试.

    Args:
        exception: 抛出的异常

    Returns:
        True: 可重试（网络超时、限流等临时错误）
        False: 不可重试（参数错误、认证失败等）
    """
    if isinstance(exception, NonRetryableError):
        return False
    if isinstance(exception, RetryableError):
        return True
    status = getattr(exception, "status_code", None)
    if status is not None:
        return status in (408, 409, 425, 429) or status >= 500
    if isinstance(exception, (ValueError, TypeError, KeyError)):
        return False
    error_msg = str(exception).lower()

    # 不可重试的错误模式
    non_retryable_patterns = [
        "invalid api key",
        "authentication",
        "unauthorized",
        "bad request",
        "invalid parameter",
        "quota",
    ]

    for pattern in non_retryable_patterns:
        if pattern in error_msg:
            return False

    kind = type(exception).__name__.lower()
    return (isinstance(exception, (TimeoutError, ConnectionError))
            or any(word in kind for word in ("timeout", "connection", "ratelimit"))
            or any(word in error_msg for word in ("timeout", "timed out", "429", "502", "503", "504", "rate limit")))


def retry_with_backoff(
    max_retries: int = 3,
    initial_delay: float = 1.0,
    backoff_factor: float = 2.0,
    retryable_check: Callable[[Exception], bool] = None,
) -> Callable:
    """指数退避重试装饰器.

    Args:
        max_retries: 最大重试次数
        initial_delay: 初始延迟（秒）
        backoff_factor: 退避因子
        retryable_check: 判断错误是否可重试的函数

    Usage:
        @retry_with_backoff(max_retries=3)
        def call_api():
            ...

        @retry_with_backoff(max_retries=3, retryable_check=is_retryable_error)
        def call_llm():
            ...
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            last_exception = None
            delay = initial_delay

            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_exception = e

                    # 判断是否可重试
                    if not (retryable_check or is_retryable_error)(e):
                        logger.warning(
                            f"[Retry] Non-retryable error in {func.__name__}: {e}"
                        )
                        raise

                    # 已经是最后一次尝试
                    if attempt >= max_retries:
                        logger.error(
                            f"[Retry] All {max_retries} retries exhausted for {func.__name__}: {e}"
                        )
                        raise

                    logger.warning(
                        f"[Retry] Attempt {attempt + 1}/{max_retries + 1} failed "
                        f"for {func.__name__}: {e}. Retrying in {delay:.1f}s..."
                    )
                    time.sleep(delay)
                    delay *= backoff_factor

            # 不应该到达这里，但以防万一
            if last_exception:
                raise last_exception
            raise RuntimeError("Retry logic error")

        return wrapper
    return decorator


def retry_async(
    max_retries: int = 3,
    initial_delay: float = 1.0,
    backoff_factor: float = 2.0,
    retryable_check: Callable[[Exception], bool] = None,
) -> Callable:
    """异步版本的指数退避重试装饰器."""
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> T:
            last_exception = None
            delay = initial_delay

            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    last_exception = e

                    if not (retryable_check or is_retryable_error)(e):
                        raise

                    if attempt >= max_retries:
                        logger.error(
                            f"[Retry] All {max_retries} retries exhausted for {func.__name__}: {e}"
                        )
                        raise

                    logger.warning(
                        f"[Retry] Attempt {attempt + 1}/{max_retries + 1} failed "
                        f"for {func.__name__}: {e}. Retrying in {delay:.1f}s..."
                    )
                    await asyncio.sleep(delay)
                    delay *= backoff_factor

            if last_exception:
                raise last_exception
            raise RuntimeError("Retry logic error")

        return wrapper
    return decorator
