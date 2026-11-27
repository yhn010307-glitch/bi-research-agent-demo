"""Display-only bridge for the pinned GPT provider's incremental report output.

The native action still owns completion and fallback. This bridge neither
changes a request nor saves a draft; its terminal value is the full report.
"""
from __future__ import annotations

import asyncio
from queue import Queue
import threading


class ReportStreamObserver:
    """Keep attempt boundaries and late output local to one report action."""

    def __init__(self):
        self.messages = Queue()
        self.finished = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self._attempt = 0

    def start(self):
        with self._lock:
            # CancelledError deliberately bypasses the native action's
            # except Exception fallback, before another HTTP request starts.
            if self._closed:
                raise asyncio.CancelledError("Report consumer closed")
            self._attempt += 1
            attempt = self._attempt
            self.messages.put(("event", {"type": "report_start", "attempt": attempt}))
            return attempt

    def chunk(self, attempt, content):
        if content:
            self._emit(attempt, "report_chunk", content=content)

    def reset(self, attempt):
        self._emit(attempt, "report_reset")

    def _emit(self, attempt, event_type, **payload):
        with self._lock:
            if not self._closed and attempt == self._attempt:
                self.messages.put(("event", {"type": event_type, "attempt": attempt, **payload}))

    def close(self):
        with self._lock:
            self._closed = True


def report_generation_events(researcher, generate):
    """Yield display events while one existing synchronous report action runs.

    A subscriber disconnect does not close this generator: the SSE registry
    owns its session producer. Explicit consumer closure suppresses late draft
    output and later fallback requests, but cannot kill an in-flight to_thread
    HTTP call. That call retains its existing usage/resource accounting.
    """
    observer = ReportStreamObserver()
    missing = object()
    previous = getattr(researcher, "_report_stream_observer", missing)
    researcher._report_stream_observer = observer

    def produce():
        try:
            terminal = ("result", generate())
        except BaseException as exc:
            # Cancellation must also wake a waiting queue consumer.
            terminal = ("error", exc)
        finally:
            # Keep a closed observer attached until the in-flight call ends,
            # so the native action cannot start its fallback after closure.
            if getattr(researcher, "_report_stream_observer", missing) is observer:
                if previous is missing:
                    del researcher._report_stream_observer
                else:
                    researcher._report_stream_observer = previous
            observer.finished.set()
        observer.messages.put(terminal)

    worker = threading.Thread(target=produce, name="report-display-bridge", daemon=True)
    try:
        worker.start()
        while True:
            kind, payload = observer.messages.get()
            if kind == "event":
                yield payload
            elif kind == "error":
                raise payload
            else:
                return payload
    finally:
        observer.close()
        if worker.ident is not None:
            # Do not block cancellation on the duration of a paid request.
            # The worker restores the callback itself after late accounting.
            worker.join(timeout=0.05)
