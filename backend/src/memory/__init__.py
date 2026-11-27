"""记忆模块 - 基于 Hindsight 设计理念的轻量级记忆系统.

提供三层记忆架构：
- WorkingMemory: 工作记忆（当前会话上下文）
- EpisodicMemory: 情景记忆（研究历史）
- SemanticMemory: 语义记忆（知识库）

使用方式：
    from src.memory.working import WorkingMemory
    from src.memory.episodic import EpisodicMemory
    from src.memory.injector import MemoryInjector
"""

from .working import WorkingMemory, ConversationMessage, MessageRole
from .episodic import EpisodicMemory, ResearchMemory, MemoryType
from .semantic import SemanticMemory, KnowledgeItem
from .injector import MemoryInjector

__all__ = [
    # 工作记忆
    "WorkingMemory",
    "ConversationMessage",
    "MessageRole",
    # 情景记忆
    "EpisodicMemory",
    "ResearchMemory",
    "MemoryType",
    # 语义记忆
    "SemanticMemory",
    "KnowledgeItem",
    # 注入器
    "MemoryInjector",
]
