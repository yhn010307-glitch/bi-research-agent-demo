"""数据库数据模型 - SQLModel."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlmodel import Field, JSON, SQLModel


__table_args__ = {"extend_existing": True}

class SessionDB(SQLModel, table=True):
    """研究会话表."""

    __tablename__ = "sessions"
    __table_args__ = {"extend_existing": True}
    __table_args__ = {"extend_existing": True}

    id: Optional[str] = Field(default=None, primary_key=True)
    topic: str = Field(index=True)
    search_scope: str = Field(default="all")
    status: str = Field(default="created")  # created/running/completed/failed/cancelled
    created_at: Optional[datetime] = Field(default_factory=datetime.now)
    updated_at: Optional[datetime] = Field(default_factory=datetime.now)
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    token_input: int = Field(default=0)
    token_output: int = Field(default=0)
    token_cost_usd: float = Field(default=0.0)


class TaskDB(SQLModel, table=True):
    """研究任务表."""

    __tablename__ = "tasks"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(foreign_key="sessions.id", index=True)
    title: str
    intent: Optional[str] = None
    query: Optional[str] = None
    status: str = Field(default="pending")  # pending/executing/completed/failed
    summary: Optional[str] = None
    sources_summary: Optional[str] = None
    created_at: Optional[datetime] = Field(default_factory=datetime.now)
    completed_at: Optional[datetime] = None


class ToolCallDB(SQLModel, table=True):
    """工具调用记录表."""

    __tablename__ = "tool_calls"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: Optional[str] = Field(foreign_key="sessions.id", index=True)
    task_id: Optional[int] = Field(foreign_key="tasks.id", index=True, default=None)
    tool_name: str = Field(index=True)  # rag/web/llm
    tool_params: Optional[dict] = Field(default=None, sa_type=JSON)
    tool_result: Optional[str] = None  # 截断后的结果
    duration_ms: Optional[int] = None
    success: int = Field(default=1)  # 1=成功, 0=失败
    error_message: Optional[str] = None
    created_at: Optional[datetime] = Field(default_factory=datetime.now)


class ReportDB(SQLModel, table=True):
    """研究报告表（含 LLM Judge 质量评分，方向 A v3.0）.

    LLM Judge 评分字段说明：
    - judge_correctness / clarity / relevance / completeness / citation：1-5 分整数
    - judge_weighted_total：加权总分（阈值 3.5 → PASS）
    - judge_verdict：PASS / FAIL / UNKNOWN
    - judge_status：success / retry / failed
    - judge_prompt_version：prompt yaml sha256 前 8 位（用于版本溯源）
    - judge_issues：JSON 字符串化的 issues 数组
    """

    __tablename__ = "reports"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(foreign_key="sessions.id", unique=True, index=True)
    outline: Optional[dict] = Field(default=None, sa_type=JSON)
    content: Optional[str] = None  # Markdown 内容
    section_index: Optional[dict] = Field(
        default=None,
        sa_type=JSON,
        description=(
            "章节索引：{section_id: {title, level, start_line, end_line, char_start, char_end}}。"
            "level=1 对应 ##，level=2 对应 ###。按 char_start 升序排列。"
        ),
    )
    created_at: Optional[datetime] = Field(default_factory=datetime.now)

    # LLM Judge 质量评分（方向 A v3.0）
    judge_correctness: Optional[int] = Field(default=None)
    judge_clarity: Optional[int] = Field(default=None)
    judge_relevance: Optional[int] = Field(default=None)
    judge_completeness: Optional[int] = Field(default=None)
    judge_citation: Optional[int] = Field(default=None)
    judge_weighted_total: Optional[float] = Field(default=None)
    judge_verdict: Optional[str] = Field(default=None)  # PASS / FAIL / UNKNOWN
    judge_status: Optional[str] = Field(default=None)  # success / retry / failed
    judge_prompt_version: Optional[str] = Field(default=None)
    judge_reasoning: Optional[str] = Field(default=None)
    judge_issues_json: Optional[str] = Field(default=None)  # JSON 字符串化的 issues 数组
    judge_scored_at: Optional[datetime] = Field(default=None)


class ChatMessageDB(SQLModel, table=True):
    """聊天消息表 - Stage 8 记忆系统"""

    __tablename__ = "chat_messages"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(foreign_key="sessions.id", index=True)
    role: str = Field(default="user")  # user/assistant/system
    content: str
    message_type: str = Field(default="chat")  # chat/research/feedback
    metadata_json: Optional[str] = None  # JSON 序列化的元数据
    created_at: Optional[datetime] = Field(default_factory=datetime.now)


class ResearchMemoryDB(SQLModel, table=True):
    """研究记忆表 - Stage 8 记忆系统

    memory_category 分层：
    - working: 工作记忆（当前会话内的活跃内容）
    - episodic: 情景记忆（会话历史、事件）
    - semantic: 语义记忆（领域知识、知识点）
    """

    __tablename__ = "research_memories"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    memory_id: str = Field(unique=True, index=True)  # 业务 ID
    session_id: str = Field(foreign_key="sessions.id", index=True)
    memory_type: str = Field(index=True)  # research/insight/question/answer/feedback
    memory_category: str = Field(default="episodic", index=True)  # working/episodic/semantic
    title: str = Field(default="")
    content: str
    summary: str = Field(default="")
    tags_json: Optional[str] = None  # JSON 序列化的标签
    relevance_score: float = Field(default=0.0)
    metadata_json: Optional[str] = None
    created_at: Optional[datetime] = Field(default_factory=datetime.now)
    updated_at: Optional[datetime] = Field(default_factory=datetime.now)


class WorkingMemoryDB(SQLModel, table=True):
    """工作记忆表 - Stage 8.2 记忆分层

    存储当前会话内的活跃内容：
    - 当前正在修改的报告章节
    - 用户最新对话的问答对
    - 当前研究的大纲结构
    """

    __tablename__ = "working_memories"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    memory_id: str = Field(unique=True, index=True)  # 业务 ID
    session_id: str = Field(foreign_key="sessions.id", index=True)
    category: str = Field(default="section")  # section/question/answer/outline
    section_id: Optional[str] = Field(default=None, index=True)  # 关联章节 ID
    title: str = Field(default="")
    content: str
    summary: str = Field(default="")
    tags_json: Optional[str] = None
    metadata_json: Optional[str] = None
    created_at: Optional[datetime] = Field(default_factory=datetime.now)
    updated_at: Optional[datetime] = Field(default_factory=datetime.now)


# =============================================================================
# CAMEL 双 Agent 评审追踪表 — S11.沙箱-5+6 生产落地
# =============================================================================

class CamelReviewTraceDB(SQLModel, table=True):
    """CAMEL 双 Agent 评审追踪表（S11.沙箱-5+6 生产集成）

    记录每轮 Reviewer + Author 的中间状态，用于：
    1. SFT 微调数据积累（reviewer_output + author_revision → 质量标签）
    2. 幻觉率 / 矛盾率量化监控
    3. 人工 spot check + 审计
    4. LLM Judge 评分历史追踪
    """

    __tablename__ = "camel_review_traces"
    __table_args__ = {"extend_existing": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(foreign_key="sessions.id", unique=True, index=True)

    # 元信息
    topic: str = Field(default="")
    difficulty: str = Field(default="")  # broad / medium / narrow / contradictions
    round_num: int = Field(default=1)  # 第几轮 CAMEL 迭代
    camel_mode: str = Field(default="real_llm")  # stub / real_llm

    # Reviewer 评审结果
    reviewer_structure_score: Optional[int] = Field(default=None)
    reviewer_logic_score: Optional[int] = Field(default=None)
    reviewer_citation_score: Optional[int] = Field(default=None)
    reviewer_verdict: Optional[str] = Field(default=None)  # PASS / FAIL
    reviewer_total_score: Optional[float] = Field(default=None)
    reviewer_issues_json: Optional[str] = Field(default=None)  # JSON 序列化 issues 列表
    reviewer_llm_model: Optional[str] = Field(default=None)
    reviewer_duration_ms: Optional[int] = Field(default=None)
    reviewer_retries: int = Field(default=0)  # tenacity 重试次数

    # Author 修订结果
    author_revision_len: Optional[int] = Field(default=None)
    author_revision_len_before: Optional[int] = Field(default=None)
    author_llm_model: Optional[str] = Field(default=None)
    author_duration_ms: Optional[int] = Field(default=None)
    author_retries: int = Field(default=0)

    # LLM Judge 5 维评分（可选，非每轮都评）
    judge_structure: Optional[int] = Field(default=None)
    judge_logic: Optional[int] = Field(default=None)
    judge_citation: Optional[int] = Field(default=None)
    judge_coverage: Optional[int] = Field(default=None)
    judge_clarity: Optional[int] = Field(default=None)
    judge_total: Optional[float] = Field(default=None)
    judge_comments: Optional[str] = Field(default=None)
    judge_model: Optional[str] = Field(default=None)

    # 降级标记
    fallback_triggered: bool = Field(default=False)  # L4 兜底是否触发
    fallback_reason: Optional[str] = Field(default=None)  # 兜底原因描述

    # 报告内容快照（用于 diff）
    report_before_review: Optional[str] = Field(default=None)  # Review 前报告
    report_after_revision: Optional[str] = Field(default=None)  # Author 修订后报告（最终稿）

    # Token 统计
    token_input: int = Field(default=0)
    token_output: int = Field(default=0)
    token_cost_usd: float = Field(default=0.0)

    created_at: Optional[datetime] = Field(default_factory=datetime.now)
