"""工作记忆 - 当前会话的上下文管理.

基于 Hindsight 的会话管理模式，提供：
- 消息缓冲区（本地内存）
- 自动历史裁剪
- 上下文注入

参考: hindsight-integrations/llamaindex/hindsight_llamaindex/memory.py
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)


class MessageRole(str, Enum):
    """消息角色"""
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass
class ConversationMessage:
    """会话消息"""
    role: MessageRole
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)
    message_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role.value,
            "content": self.content,
            "timestamp": self.timestamp,
            "metadata": self.metadata,
            "message_id": self.message_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ConversationMessage":
        return cls(
            role=MessageRole(data["role"]),
            content=data["content"],
            timestamp=data.get("timestamp", time.time()),
            metadata=data.get("metadata", {}),
            message_id=data.get("message_id", uuid.uuid4().hex[:12]),
        )


class WorkingMemory:
    """工作记忆 - 管理当前会话的上下文

    特性：
    - 本地消息缓冲区
    - 自动历史裁剪（防止上下文溢出）
    - 上下文格式化（用于 LLM 注入）

    使用方式：
        memory = WorkingMemory(session_id="research-123")
        memory.add_message(MessageRole.USER, "我想研究深度学习")
        memory.add_message(MessageRole.ASSISTANT, "好的，我来帮你...")
        context = memory.get_context()
    """

    DEFAULT_SYSTEM_PROMPT = """你是一个专业的科研助手，正在帮助用户进行文献综述研究。
请基于提供的上下文信息，回答用户的问题。

当前时间：{current_time}
"""

    def __init__(
        self,
        session_id: str,
        max_messages: int = 50,
        max_tokens: int = 8000,
        system_prompt: str | None = None,
    ):
        """
        Args:
            session_id: 会话 ID
            max_messages: 最大保留消息数
            max_tokens: 最大 token 数（粗略估计）
            system_prompt: 系统提示词模板
        """
        self.session_id = session_id
        self.max_messages = max_messages
        self.max_tokens = max_tokens
        self.system_prompt = system_prompt or self.DEFAULT_SYSTEM_PROMPT
        self._messages: list[ConversationMessage] = []
        self._created_at = time.time()
        self._last_access = time.time()

    def add_message(
        self,
        role: MessageRole,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> ConversationMessage:
        """添加消息到工作记忆"""
        message = ConversationMessage(
            role=role,
            content=content,
            metadata=metadata or {},
        )
        self._messages.append(message)
        self._last_access = time.time()
        self._trim_history()
        return message

    def add_user_message(self, content: str, metadata: dict[str, Any] | None = None) -> ConversationMessage:
        """添加用户消息"""
        return self.add_message(MessageRole.USER, content, metadata)

    def add_assistant_message(self, content: str, metadata: dict[str, Any] | None = None) -> ConversationMessage:
        """添加助手消息"""
        return self.add_message(MessageRole.ASSISTANT, content, metadata)

    def add_system_message(self, content: str, metadata: dict[str, Any] | None = None) -> ConversationMessage:
        """添加系统消息"""
        return self.add_message(MessageRole.SYSTEM, content, metadata)

    def _trim_history(self) -> None:
        """裁剪历史消息，防止上下文溢出"""
        if len(self._messages) > self.max_messages:
            system_messages = [m for m in self._messages if m.role == MessageRole.SYSTEM]
            other_messages = [m for m in self._messages if m.role != MessageRole.SYSTEM]
            self._messages = system_messages + other_messages[-self.max_messages:]

    def get_messages(self) -> list[ConversationMessage]:
        """获取所有消息"""
        self._last_access = time.time()
        return list(self._messages)

    def get_context(self, max_history: int = 20) -> str:
        """获取格式化的上下文字符串，用于 LLM 注入

        Args:
            max_history: 最大历史消息数

        Returns:
            格式化的上下文字符串
        """
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        context = self.system_prompt.format(current_time=current_time)

        messages = self._messages[-max_history:] if max_history > 0 else self._messages
        if not messages:
            return context

        history_parts = []
        for msg in messages:
            role_name = {"system": "系统", "user": "用户", "assistant": "助手", "tool": "工具"}[msg.role.value]
            history_parts.append(f"{role_name}: {msg.content}")

        if history_parts:
            context += "\n\n" + "=" * 50 + "\n"
            context += "【对话历史】\n" + "\n".join(history_parts)

        return context

    def get_llm_messages(self, max_history: int = 20) -> list[dict[str, str]]:
        """获取适合 LLM API 的消息格式"""
        messages = self._messages[-max_history:] if max_history > 0 else self._messages
        return [{"role": msg.role.value, "content": msg.content} for msg in messages]

    def get_recent_messages(self, n: int = 5) -> list[ConversationMessage]:
        """获取最近 n 条消息"""
        return self._messages[-n:] if n > 0 else []

    def clear(self) -> None:
        """清空工作记忆（保留系统消息）"""
        system_messages = [m for m in self._messages if m.role == MessageRole.SYSTEM]
        self._messages = system_messages

    def reset(self) -> None:
        """完全重置工作记忆"""
        self._messages = []
        self._created_at = time.time()

    def to_dict(self) -> dict[str, Any]:
        """序列化为字典"""
        return {
            "session_id": self.session_id,
            "max_messages": self.max_messages,
            "max_tokens": self.max_tokens,
            "messages": [m.to_dict() for m in self._messages],
            "created_at": self._created_at,
            "last_access": self._last_access,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkingMemory":
        """从字典反序列化"""
        instance = cls(
            session_id=data["session_id"],
            max_messages=data.get("max_messages", 50),
            max_tokens=data.get("max_tokens", 8000),
        )
        instance._messages = [ConversationMessage.from_dict(m) for m in data.get("messages", [])]
        instance._created_at = data.get("created_at", time.time())
        instance._last_access = data.get("last_access", time.time())
        return instance

    def __len__(self) -> int:
        return len(self._messages)

    def __repr__(self) -> str:
        return f"WorkingMemory(session_id={self.session_id!r}, messages={len(self._messages)})"
