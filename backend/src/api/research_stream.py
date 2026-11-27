"""Own one research producer per session and replay its events to SSE clients.

The ownership/cleanup boundary follows GPT Researcher's WebSocketManager at
3582a6841fe7dc801e2a34e34ee408641aea9bce. The existing SSE protocol is retained:
disconnecting a subscriber never starts another research task on reconnect.
"""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any


class SessionConflict(ValueError):
    """A session ID is already bound to different research input."""


@dataclass
class ResearchRun:
    session_id: str
    topic: str
    search_scope: str
    events: list[dict[str, Any]] = field(default_factory=list)
    finished: bool = False
    finished_at: float | None = None
    condition: threading.Condition = field(default_factory=threading.Condition)
    custom_prompt: str = ""

    def append(self, event: dict[str, Any]) -> None:
        event = dict(event)
        if event.get("type") == "error":
            message = event.get("message") or event.get("detail") or "研究失败"
            event.update(message=message, detail=message)
        with self.condition:
            self.events.append(event)
            if event.get("type") in {"done", "error"}:
                self.finished = True
                self.finished_at = time.monotonic()
            self.condition.notify_all()

    def iter_sse(self, after_id: int = 0) -> Iterator[str]:
        """Replay unseen events, then wait for the existing producer's output."""
        cursor = max(0, after_id)
        while True:
            with self.condition:
                if cursor >= len(self.events) and not self.finished:
                    self.condition.wait(timeout=15)
                pending = list(enumerate(self.events[cursor:], start=cursor + 1))
                finished = self.finished
            for event_id, event in pending:
                cursor = event_id
                yield f"id: {event_id}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            if finished:
                return
            if not pending:
                yield ": keep-alive\n\n"


class ResearchRunRegistry:
    """Process-local producers; completed runs expire and reload from storage."""

    def __init__(self, retention_seconds: float = 3600, max_completed: int = 128):
        self._runs: dict[str, ResearchRun] = {}
        self._lock = threading.RLock()
        self._retention_seconds = retention_seconds
        self._max_completed = max_completed

    def _prune(self) -> None:
        completed = sorted(
            (run for run in self._runs.values() if run.finished_at is not None),
            key=lambda run: run.finished_at or 0,
        )
        now = time.monotonic()
        excess = max(0, len(completed) - self._max_completed)
        for index, run in enumerate(completed):
            if index < excess or now - (run.finished_at or now) > self._retention_seconds:
                self._runs.pop(run.session_id, None)

    def get(self, session_id: str) -> ResearchRun | None:
        with self._lock:
            return self._runs.get(session_id)

    def discard(self, session_id: str) -> None:
        with self._lock:
            run = self._runs.get(session_id)
            if run and not run.finished:
                raise SessionConflict("研究仍在进行，请完成后再删除会话")
            self._runs.pop(session_id, None)

    def get_or_start(
        self,
        session_id: str,
        topic: str,
        search_scope: str,
        producer: Callable[[], Iterable[dict[str, Any]]],
        *, custom_prompt: str = "",
    ) -> ResearchRun:
        with self._lock:
            self._prune()
            existing = self._runs.get(session_id)
            if existing:
                if (existing.topic, existing.search_scope, existing.custom_prompt) != (topic, search_scope, custom_prompt):
                    raise SessionConflict("该会话已绑定其他主题或检索范围，请创建新会话")
                return existing
            run = ResearchRun(session_id, topic, search_scope)
            run.custom_prompt = custom_prompt
            self._runs[session_id] = run
            threading.Thread(
                target=self._produce, args=(run, producer),
                name=f"research-{session_id}", daemon=True,
            ).start()
            return run

    @staticmethod
    def _produce(run: ResearchRun, producer: Callable[[], Iterable[dict[str, Any]]]) -> None:
        iterator = None
        try:
            iterator = iter(producer())
            for event in iterator:
                run.append(event)
                if run.finished:
                    break
            if not run.finished:
                if any(event.get("type") == "final_report" for event in run.events):
                    run.append({"type": "done"})
                else:
                    run.append({"type": "error", "message": "研究未返回完成结果"})
        except Exception as exc:
            run.append({"type": "error", "message": str(exc) or "研究失败"})
        finally:
            close = getattr(iterator, "close", None)
            if close:
                close()
