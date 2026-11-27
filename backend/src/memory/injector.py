"""记忆注入器 - 将记忆融入 LLM 上下文.

基于 Hindsight 的记忆注入模式，提供：
- 工作记忆上下文注入
- 情景记忆检索和注入
- 语义记忆检索和注入
- 统一的上下文组装

参考: hindsight-integrations/litellm/hindsight_litellm/wrappers.py
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from .working import WorkingMemory, MessageRole
from .episodic import EpisodicMemory, ResearchMemory, MemoryType
from .semantic import SemanticMemory

logger = logging.getLogger(__name__)


class MemoryInjector:
    """记忆注入器 - 将记忆融入 LLM 调用

    提供三层记忆的检索和注入：
    1. Working Memory（工作记忆）：当前会话上下文
    2. Episodic Memory（情景记忆）：研究历史
    3. Semantic Memory（语义记忆）：知识库

    使用方式：
        injector = MemoryInjector(session_id="research-123")
        context = injector.inject_context(user_query="深度学习最新进展")
    """

    DEFAULT_INJECT_TEMPLATE = """【相关记忆】
{relevant_memories}

【对话历史】
{conversation_history}
"""

    def __init__(
        self,
        session_id: str,
        working_memory: WorkingMemory | None = None,
        episodic_memory: EpisodicMemory | None = None,
        semantic_memory: SemanticMemory | None = None,
        max_context_tokens: int = 4000,
    ):
        """
        Args:
            session_id: 会话 ID
            working_memory: 工作记忆实例
            episodic_memory: 情景记忆实例
            semantic_memory: 语义记忆实例
            max_context_tokens: 最大上下文 token 数（粗略估计）
        """
        self.session_id = session_id
        self.working_memory = working_memory or WorkingMemory(session_id=session_id)
        self.episodic_memory = episodic_memory or EpisodicMemory()
        self.semantic_memory = semantic_memory or SemanticMemory()
        self.max_context_tokens = max_context_tokens

    def inject_context(
        self,
        user_query: str,
        include_history: bool = True,
        include_memories: bool = True,
        max_history: int = 10,
    ) -> str:
        """生成融合上下文字符串

        Args:
            user_query: 用户查询
            include_history: 是否包含对话历史
            include_memories: 是否包含检索到的记忆
            max_history: 最大历史消息数

        Returns:
            融合后的上下文字符串
        """
        parts = []

        # 1. 工作记忆上下文
        if include_history:
            context = self.working_memory.get_context(max_history=max_history)
            if context:
                parts.append(f"【当前会话】\n{context}")

        # 2. 情景记忆检索
        if include_memories:
            relevant_memories = self._get_relevant_memories(user_query)
            if relevant_memories:
                parts.append(f"【相关记忆】\n{relevant_memories}")

        if not parts:
            return ""

        return "\n\n".join(parts)

    def _get_relevant_memories(self, query: str, limit: int = 3) -> str:
        """获取相关记忆"""
        parts = []

        # 情景记忆检索
        episodic_results = self.episodic_memory.recall(
            query=query,
            session_id=self.session_id,
            limit=limit,
        )

        if episodic_results:
            episodic_parts = ["【情景记忆】"]
            for m in episodic_results:
                if m.memory_type == MemoryType.RESEARCH:
                    episodic_parts.append(f"- {m.title}\n  {m.summary}")
                elif m.memory_type == MemoryType.INSIGHT:
                    episodic_parts.append(f"- 洞察: {m.content[:100]}...")
                elif m.memory_type == MemoryType.QUESTION:
                    episodic_parts.append(f"- 问题: {m.content[:100]}...")
            if len(episodic_parts) > 1:
                parts.append("\n".join(episodic_parts[:limit + 1]))

        # 语义记忆检索
        semantic_results = self.semantic_memory.search(query=query, limit=limit)
        if semantic_results:
            semantic_parts = ["【知识库】"]
            for item in semantic_results:
                semantic_parts.append(f"- {item.title}: {item.content[:100]}...")
            if len(semantic_parts) > 1:
                parts.append("\n".join(semantic_parts[:limit + 1]))

        return "\n\n".join(parts) if parts else ""

    def inject_llm_messages(
        self,
        user_query: str,
        system_prompt: str = "",
        max_history: int = 10,
    ) -> list[dict[str, str]]:
        """生成适合 LLM API 的消息列表

        Args:
            user_query: 用户查询
            system_prompt: 系统提示词
            max_history: 最大历史消息数

        Returns:
            消息列表 [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}]
        """
        messages = []

        # 系统消息
        if system_prompt:
            system_content = system_prompt
        else:
            system_content = "你是一个专业的科研助手。"

        # 注入记忆上下文
        context = self.inject_context(user_query=user_query, max_history=max_history)
        if context:
            system_content += f"\n\n{context}"

        messages.append({"role": "system", "content": system_content})

        # 对话历史
        history_messages = self.working_memory.get_llm_messages(max_history=max_history)
        messages.extend(history_messages)

        # 当前用户消息
        messages.append({"role": "user", "content": user_query})

        return messages

    def store_interaction(
        self,
        user_query: str,
        assistant_response: str,
        metadata: dict[str, Any] | None = None,
    ) -> tuple:
        """存储一次交互

        Args:
            user_query: 用户查询
            assistant_response: 助手回答
            metadata: 元数据

        Returns:
            (工作记忆消息, 情景记忆)
        """
        # 存储到工作记忆
        user_msg = self.working_memory.add_user_message(user_query, metadata)
        assistant_msg = self.working_memory.add_assistant_message(assistant_response, metadata)

        # 存储到情景记忆
        q_mem, a_mem = self.episodic_memory.store_conversation(
            session_id=self.session_id,
            question=user_query,
            answer=assistant_response,
            metadata=metadata,
        )

        return (user_msg, assistant_msg), (q_mem, a_mem)

    def store_research(
        self,
        topic: str,
        outline: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> ResearchMemory:
        """存储研究会话"""
        return self.episodic_memory.store_research(
            session_id=self.session_id,
            topic=topic,
            outline=outline,
            content=content,
            metadata=metadata,
        )

    def get_conversation_summary(self) -> str:
        """获取会话摘要"""
        recent = self.working_memory.get_recent_messages(5)
        if not recent:
            return ""

        lines = []
        for msg in recent:
            role = {"system": "系统", "user": "用户", "assistant": "助手"}[msg.role.value]
            lines.append(f"{role}: {msg.content[:100]}")

        return "\n".join(lines)

    def __repr__(self) -> str:
        return f"MemoryInjector(session_id={self.session_id!r})"
