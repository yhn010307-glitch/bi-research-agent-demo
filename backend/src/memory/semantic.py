"""语义记忆 - 基于向量检索的知识管理.

提供：
- 简单关键词索引
- 嵌入向量检索（可选）
- 知识库管理

注：由于 BI_Agent 使用 DashScope，暂不依赖外部向量数据库。
使用简单的关键词匹配作为 fallback。
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class KnowledgeItem:
    """知识条目"""
    knowledge_id: str
    content: str
    title: str = ""
    source: str = ""
    category: str = ""
    tags: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "knowledge_id": self.knowledge_id,
            "content": self.content,
            "title": self.title,
            "source": self.source,
            "category": self.category,
            "tags": self.tags,
            "created_at": self.created_at,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "KnowledgeItem":
        return cls(
            knowledge_id=data["knowledge_id"],
            content=data["content"],
            title=data.get("title", ""),
            source=data.get("source", ""),
            category=data.get("category", ""),
            tags=data.get("tags", []),
            created_at=data.get("created_at", time.time()),
            metadata=data.get("metadata", {}),
        )


class SemanticMemory:
    """语义记忆 - 知识库管理

    提供：
    - 知识条目存储
    - 关键词检索
    - 知识分类

    使用方式：
        semantic = SemanticMemory()
        semantic.add_knowledge("深度学习是...", title="深度学习简介", category="AI")
        results = semantic.search("深度学习")
    """

    def __init__(self, data_dir: str | None = None):
        if data_dir is None:
            data_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "memory")
        self.data_dir = os.path.join(data_dir, "semantic")
        os.makedirs(self.data_dir, exist_ok=True)
        self._knowledge_base: list[KnowledgeItem] = []
        self._load_knowledge_base()

    def _get_storage_path(self) -> str:
        return os.path.join(self.data_dir, "knowledge_base.json")

    def _load_knowledge_base(self) -> None:
        """从磁盘加载知识库"""
        import json
        storage_path = self._get_storage_path()
        if os.path.exists(storage_path):
            try:
                with open(storage_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._knowledge_base = [KnowledgeItem.from_dict(k) for k in data]
                logger.info(f"Loaded {len(self._knowledge_base)} knowledge items")
            except Exception as e:
                logger.error(f"Failed to load knowledge base: {e}")

    def _save_knowledge_base(self) -> None:
        """保存知识库到磁盘"""
        import json
        try:
            storage_path = self._get_storage_path()
            data = [k.to_dict() for k in self._knowledge_base]
            with open(storage_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Failed to save knowledge base: {e}")

    def add_knowledge(
        self,
        content: str,
        title: str = "",
        source: str = "",
        category: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> KnowledgeItem:
        """添加知识条目"""
        item = KnowledgeItem(
            knowledge_id=uuid.uuid4().hex[:12],
            content=content,
            title=title or content[:50],
            source=source,
            category=category,
            tags=tags or [],
            metadata=metadata or {},
        )
        self._knowledge_base.append(item)
        self._save_knowledge_base()
        return item

    def search(self, query: str, category: str | None = None, limit: int = 5) -> list[KnowledgeItem]:
        """搜索知识库（关键词匹配）"""
        results = []
        query_lower = query.lower()

        for item in self._knowledge_base:
            if category and item.category != category:
                continue

            score = 0.0
            if query_lower in item.content.lower():
                score += 1.0
            if query_lower in item.title.lower():
                score += 0.5
            if query_lower in item.source.lower():
                score += 0.3
            for tag in item.tags:
                if query_lower in tag.lower():
                    score += 0.2

            if score > 0:
                results.append((score, item))

        results.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in results[:limit]]

    def get_knowledge_by_id(self, knowledge_id: str) -> KnowledgeItem | None:
        """根据 ID 获取知识条目"""
        for item in self._knowledge_base:
            if item.knowledge_id == knowledge_id:
                return item
        return None

    def delete_knowledge(self, knowledge_id: str) -> bool:
        """删除知识条目"""
        for i, item in enumerate(self._knowledge_base):
            if item.knowledge_id == knowledge_id:
                del self._knowledge_base[i]
                self._save_knowledge_base()
                return True
        return False

    def __len__(self) -> int:
        return len(self._knowledge_base)
