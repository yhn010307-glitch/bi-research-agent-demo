"""Request-local bindings for the native helper; no role/prompt/parser logic."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import sys
from typing import Any, Callable

from loguru import logger as native_logger


@dataclass(frozen=True)
class Dependencies:
    config: Any
    completion: Callable
    on_error: Callable | None = None


_bound: ContextVar[Dependencies | None] = ContextVar("gpt_review_dependencies", default=None)


def current_dependencies():
    value = _bound.get()
    if value is None:
        raise RuntimeError("GPT review dependencies have not been bound for this request")
    return value


def Config():
    return current_dependencies().config


async def create_chat_completion(**kwargs):
    return await current_dependencies().completion(**kwargs)


class _ObservedLogger:
    def error(self, message):
        # Called from the native helper's except block: preserve that exception
        # before it is swallowed, including parser and conversion failures.
        bound, error = _bound.get(), sys.exc_info()[1]
        if bound is not None and bound.on_error is not None and error is not None:
            bound.on_error(error)
        native_logger.error(message)


logger = _ObservedLogger()


@contextmanager
def bind_dependencies(*, config, completion, on_error=None):
    token = _bound.set(Dependencies(config, completion, on_error))
    try:
        yield
    finally:
        _bound.reset(token)
