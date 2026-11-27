"""Dependency interface only; selection/execution remain in upstream modules.

The hosting research request supplies its existing model clients explicitly.
No default provider, credentials, network call, retry or model switching here.
ContextVar isolates concurrent research requests without global monkeypatches.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class Dependencies:
    completion: Callable
    provider_factory: Callable


_bound: ContextVar[Dependencies | None] = ContextVar("gpt_mcp_dependencies", default=None)


def current_dependencies() -> Dependencies:
    value = _bound.get()
    if value is None:
        raise RuntimeError("GPT MCP model dependencies have not been bound for this request")
    return value


@contextmanager
def bind_dependencies(*, completion: Callable, provider_factory: Callable):
    token = _bound.set(Dependencies(completion, provider_factory))
    try:
        yield
    finally:
        _bound.reset(token)


async def create_chat_completion(*args: Any, **kwargs: Any):
    return await current_dependencies().completion(*args, **kwargs)


class GenericLLMProvider:
    @classmethod
    def from_provider(cls, provider: str, **kwargs: Any):
        return current_dependencies().provider_factory(provider, **kwargs)
