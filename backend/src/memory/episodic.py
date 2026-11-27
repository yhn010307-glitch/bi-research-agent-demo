"""情景记忆 - 研究历史的持久化管理.

基于 Hindsight 的记忆存储模式，提供：
- 研究会话的持久化存储
- 记忆检索和查询
- 与工作记忆的融合

参考: hindsight-integrations/litellm/hindsight_litellm/wrappers.py
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)


class MemoryType(str, Enum):
    """记忆类型"""
    RESEARCH = "research"  # 研究会话
    INSIGHT = "insight"    # 研究洞察
    QUESTION = "question"  # 用户问题
    ANSWER = "answer"      # AI 回答
    FEEDBACK = "feedback"  # 用户反馈


@dataclass
class ResearchMemory:
    """研究记忆单元"""
    memory_id: str
    session_id: str
    memory_type: MemoryType
    content: str
    title: str = ""
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    tags: list[str] = field(default_factory=list)
    relevance_score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "session_id": self.session_id,
            "memory_type": self.memory_type.value,
            "content": self.content,
            "title": self.title,
            "summary": self.summary,
            "metadata": self.metadata,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "tags": self.tags,
            "relevance_score": self.relevance_score,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ResearchMemory":
        return cls(
            memory_id=data["memory_id"],
            session_id=data["session_id"],
            memory_type=MemoryType(data["memory_type"]),
            content=data["content"],
            title=data.get("title", ""),
            summary=data.get("summary", ""),
            metadata=data.get("metadata", {}),
            created_at=data.get("created_at", time.time()),
            updated_at=data.get("updated_at", time.time()),
            tags=data.get("tags", []),
            relevance_score=data.get("relevance_score", 0.0),
        )


class EpisodicMemory:
    """情景记忆 - 研究历史的持久化管理

    提供：
    - 研究会话的存储和检索
    - 基于时间的记忆查询
    - 记忆融合（融合多个相关记忆）

    使用方式：
        memory = EpisodicMemory(data_dir="data/memory")
        memory.store_research(session_id="123", content="深度学习研究...")
        results = memory.recall(query="深度学习")
    """

    def __init__(self, data_dir: str | None = None):
        """
        Args:
            data_dir: 记忆存储目录，默认为 data/memory
        """
        if data_dir is None:
            data_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "memory")
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._memories: list[ResearchMemory] = []
        self._load_memories()

    def _get_storage_path(self) -> Path:
        return self.data_dir / "episodic_memories.json"

    def _load_memories(self) -> None:
        """从磁盘加载记忆"""
        storage_path = self._get_storage_path()
        if storage_path.exists():
            try:
                with open(storage_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._memories = [ResearchMemory.from_dict(m) for m in data]
                logger.info(f"Loaded {len(self._memories)} memories from disk")
            except Exception as e:
                logger.error(f"Failed to load memories: {e}")
                self._memories = []
        else:
            self._memories = []

    def _save_memories(self) -> None:
        """保存记忆到磁盘"""
        try:
            storage_path = self._get_storage_path()
            data = [m.to_dict() for m in self._memories]
            with open(storage_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.debug(f"Saved {len(self._memories)} memories to disk")
        except Exception as e:
            logger.error(f"Failed to save memories: {e}")

    def store_memory(
        self,
        session_id: str,
        memory_type: MemoryType,
        content: str,
        title: str = "",
        summary: str = "",
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> ResearchMemory:
        """存储记忆

        Args:
            session_id: 会话 ID
            memory_type: 记忆类型
            content: 记忆内容
            title: 标题
            summary: 摘要
            metadata: 元数据
            tags: 标签

        Returns:
            创建的记忆对象
        """
        memory = ResearchMemory(
            memory_id=uuid.uuid4().hex[:12],
            session_id=session_id,
            memory_type=memory_type,
            content=content,
            title=title,
            summary=summary,
            metadata=metadata or {},
            tags=tags or [],
        )
        self._memories.append(memory)
        self._save_memories()
        logger.info(f"Stored memory {memory.memory_id} for session {session_id}")
        return memory

    def store_research(
        self,
        session_id: str,
        topic: str,
        outline: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> ResearchMemory:
        """存储研究会话

        Args:
            session_id: 会话 ID
            topic: 研究主题
            outline: 研究大纲
            content: 研究内容
            metadata: 元数据

        Returns:
            创建的记忆对象
        """
        return self.store_memory(
            session_id=session_id,
            memory_type=MemoryType.RESEARCH,
            content=content,
            title=f"研究：{topic}",
            summary=self._generate_summary(content),
            metadata={
                "topic": topic,
                "outline": outline,
                **(metadata or {}),
            },
            tags=["research", topic[:20] if topic else "unknown"],
        )

    def store_insight(
        self,
        session_id: str,
        content: str,
        source: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> ResearchMemory:
        """存储研究洞察"""
        return self.store_memory(
            session_id=session_id,
            memory_type=MemoryType.INSIGHT,
            content=content,
            title="研究洞察",
            metadata={"source": source, **(metadata or {})},
            tags=["insight"],
        )

    def store_conversation(
        self,
        session_id: str,
        question: str,
        answer: str,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[ResearchMemory, ResearchMemory]:
        """存储问答对

        Returns:
            (问题记忆, 回答记忆)
        """
        q_memory = self.store_memory(
            session_id=session_id,
            memory_type=MemoryType.QUESTION,
            content=question,
            title="用户问题",
            metadata=metadata,
            tags=["conversation"],
        )
        a_memory = self.store_memory(
            session_id=session_id,
            memory_type=MemoryType.ANSWER,
            content=answer,
            title="AI 回答",
            metadata={**({"question_id": q_memory.memory_id} if q_memory else {}), **(metadata or {})},
            tags=["conversation", "response"],
        )
        return q_memory, a_memory

    def _generate_summary(self, content: str, max_length: int = 200) -> str:
        """生成内容摘要"""
        if len(content) <= max_length:
            return content
        return content[:max_length] + "..."

    def recall(
        self,
        query: str,
        session_id: str | None = None,
        memory_type: MemoryType | None = None,
        limit: int = 5,
    ) -> list[ResearchMemory]:
        """检索相关记忆（基于关键词匹配）

        Args:
            query: 查询文本
            session_id: 限定会话 ID
            memory_type: 限定记忆类型
            limit: 返回数量限制

        Returns:
            相关记忆列表
        """
        results = []
        query_lower = query.lower()

        for memory in reversed(self._memories):
            # 会话过滤
            if session_id and memory.session_id != session_id:
                continue

            # 类型过滤
            if memory_type and memory.memory_type != memory_type:
                continue

            # 关键词匹配
            score = 0.0
            if query_lower in memory.content.lower():
                score += 1.0
            if query_lower in memory.title.lower():
                score += 0.5
            if query_lower in memory.summary.lower():
                score += 0.3
            for tag in memory.tags:
                if query_lower in tag.lower():
                    score += 0.2

            if score > 0:
                memory.relevance_score = score
                results.append(memory)

        # 按相关性排序
        results.sort(key=lambda m: m.relevance_score, reverse=True)
        return results[:limit]

    def get_session_memories(self, session_id: str) -> list[ResearchMemory]:
        """获取会话的所有记忆"""
        return [m for m in self._memories if m.session_id == session_id]

    def get_recent_memories(self, limit: int = 10) -> list[ResearchMemory]:
        """获取最近的记忆"""
        return sorted(self._memories, key=lambda m: m.created_at, reverse=True)[:limit]

    def get_research_summary(self, session_id: str) -> str:
        """获取研究会话摘要"""
        memories = self.get_session_memories(session_id)
        if not memories:
            return ""

        research_memories = [m for m in memories if m.memory_type == MemoryType.RESEARCH]
        if research_memories:
            latest = research_memories[-1]
            return f"主题：{latest.metadata.get('topic', '未知')}\n\n{latest.summary}"

        return "\n".join([f"- {m.title}: {m.summary}" for m in memories[:5]])

    def merge_memories(self, memory_ids: list[str]) -> str:
        """融合多个记忆为一个上下文

        Args:
            memory_ids: 记忆 ID 列表

        Returns:
            融合后的上下文字符串
        """
        memories = []
        for mid in memory_ids:
            for m in self._memories:
                if m.memory_id == mid:
                    memories.append(m)
                    break

        if not memories:
            return ""

        parts = []
        for m in memories:
            if m.memory_type == MemoryType.RESEARCH:
                parts.append(f"【研究】{m.title}\n{m.content}")
            elif m.memory_type == MemoryType.INSIGHT:
                parts.append(f"【洞察】{m.content}")
            elif m.memory_type == MemoryType.QUESTION:
                parts.append(f"【问题】{m.content}")
            elif m.memory_type == MemoryType.ANSWER:
                parts.append(f"【回答】{m.content}")

        return "\n\n".join(parts)

    def delete_memory(self, memory_id: str) -> bool:
        """删除记忆"""
        for i, m in enumerate(self._memories):
            if m.memory_id == memory_id:
                del self._memories[i]
                self._save_memories()
                return True
        return False

    def clear_session(self, session_id: str) -> int:
        """清空会话的所有记忆"""
        original_len = len(self._memories)
        self._memories = [m for m in self._memories if m.session_id != session_id]
        if len(self._memories) < original_len:
            self._save_memories()
        return original_len - len(self._memories)

    def __len__(self) -> int:
        return len(self._memories)

    def __repr__(self) -> str:
        return f"EpisodicMemory(memories={len(self._memories)})"
