"""Persist specified sources as part of BI's existing research-session identity.

GPT Researcher 3582a684 accepts source_urls independently of model config.
This adapter keeps that input on a saved BI session so reconnecting cannot
silently reuse another source set or launch another paid task.
"""
from __future__ import annotations

import json
import threading

from src.db import database

_lock = threading.RLock()


def get_source_urls(session_id: str) -> list[str]:
    """Read the exact ordered list; old sessions have no specified sources."""
    with _lock:
        records = database.get_working_memories(session_id, category="source_urls")
        if not records:
            return []
        if len(records) != 1:
            raise ValueError("会话指定来源记录不唯一，请检查会话")
        try:
            urls = json.loads(records[0].content)
        except (ValueError, TypeError) as exc:
            raise ValueError("会话指定来源记录无法读取") from exc
        if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
            raise ValueError("会话指定来源必须为 URL 列表")
        return urls


def bind_source_urls(session_id: str, source_urls: list[str], *, allow_new: bool = False) -> list[str]:
    """Bind a created session once; active/finalized sessions must match."""
    if not isinstance(source_urls, list) or not all(isinstance(url, str) for url in source_urls):
        raise ValueError("source_urls 必须为 URL 列表")
    with _lock:
        current = get_source_urls(session_id)
        if current == source_urls:
            return list(current)
        session = database.get_session_by_id(session_id)
        if current or not allow_new or session is None or session.status != "created":
            raise ValueError("会话指定来源与已有记录不一致，请创建新会话")
        # Empty legacy input needs no new memory row. The branch only runs
        # for a nonempty first binding; source order/content are not rewritten.
        database.create_working_memory(
            f"{session_id}:source-urls", session_id, "source_urls",
            json.dumps(source_urls, ensure_ascii=False),
        )
        return list(source_urls)
