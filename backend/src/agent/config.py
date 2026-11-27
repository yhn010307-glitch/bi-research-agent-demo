"""Configuration management for BI_Agent."""

from __future__ import annotations

import os
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


# GPT Researcher 3582a684 config/variables/default.py::USER_AGENT.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36 Edg/119.0.0.0"
)


class SearchAPI(Enum):
    """支持的搜索API类型"""
    DUCKDUCKGO = "duckduckgo"
    TAVILY = "tavily"
    BING = "bing"
    EXA = "exa"


class SearchScope(str, Enum):
    """资料来源范围；不限制模型服务的调用方式。"""

    ALL = "all"
    BI_ONLY = "bi_only"
    WEB_ONLY = "web_only"


class Configuration(BaseModel):
    """BI_Agent 配置选项"""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    # LLM 配置
    llm_provider: str = Field(
        default="dashscope",
        description="LLM 提供商 (dashscope)"
    )
    dashscope_api_key: Optional[str] = Field(
        default=None,
        description="DashScope API Key"
    )
    openai_api_key: Optional[str] = None
    openai_base_url: Optional[str] = None
    llm_model_id: str = Field(
        default="qwen3.8-27b",
        description="LLM 模型 ID (qwen3.8-27b/qwen3.7-flash-2026-07-15/qwen3.8-flash/kimi-k3/deepseek-v4-flash-0731)"
    )
    llm_max_attempts: int = Field(default=3, ge=1, le=10)
    llm_base_url: Optional[str] = None
    # GPT's explicit writing override does not skip automatic agent selection.
    agent_role: Optional[str] = None
    llm_kwargs: dict[str, Any] = Field(default_factory=dict)
    # GPT config/variables/default.py TOTAL_WORDS / SMART_TOKEN_LIMIT.
    report_total_words: int = Field(default=1200, ge=1)
    report_max_tokens: int = Field(default=12000, ge=1)
    # GPT query_processing.py uses this on its second strategic attempt;
    # the final smart attempt uses smart_token_limit (the report limit below).
    strategic_token_limit: int = Field(default=8000, ge=1)
    temperature: float = Field(default=0.4, ge=0, le=2)

    # 搜索配置
    search_scope: SearchScope = SearchScope.ALL
    search_api: SearchAPI = Field(
        default=SearchAPI.TAVILY,
        description="Web 搜索 API"
    )
    search_api_key: Optional[str] = None
    user_agent: str = DEFAULT_USER_AGENT
    max_search_results_per_query: int = Field(default=5, ge=1)
    max_iterations: int = Field(default=3, ge=1)
    # BI already has a direct retriever. Opt-in adds GPT's MCP fast path;
    # no MCP servers or additional model calls are enabled by default.
    mcp_strategy: Literal["disabled", "fast"] = "disabled"
    # Opt-in pinned Editor review loop; task guidelines come from custom_prompt.
    enable_gpt_review: bool = False
    # multi_agents/agents/draft_review.py::DEFAULT_MAX_DRAFT_REVISIONS.
    max_draft_revisions: int = Field(default=3, ge=0)
    # This product implements the pinned native keyword/none branches only.
    context_filter: Literal["keyword", "none"] = "keyword"
    # Historical config compatibility; native context selection ignores it.
    context_max_chars: int = Field(default=24000, ge=1000, deprecated=True)

    # Historical configuration compatibility only. The GPT-only runtime does
    # not execute evidence scoring/summarization or per-section source caps.
    evidence_k: int = Field(default=10, ge=1)
    answer_max_sources: int = Field(default=5, ge=1)
    evidence_relevance_score_cutoff: int = Field(default=1, ge=0, le=10)
    evidence_summary_length: str = Field(default="about 100 words", min_length=1)

    # RAG 配置
    enable_rag: bool = Field(
        default=True,
        description="是否启用本地 RAG 检索"
    )
    rag_top_k: int = Field(
        default=5,
        ge=1,
        description="RAG 检索返回结果数量"
    )

    # CAMEL 双 Agent 评审配置（S11.沙箱-5+6 生产集成）
    enable_camel_review: bool = Field(
        default=False,
        description="报告生成后是否启用 CAMEL 双 Agent 评审（Reviewer + Author）"
    )
    camel_max_rounds: int = Field(
        default=1,
        ge=1,
        le=3,
        description="CAMEL 最大迭代轮数（1-3）"
    )
    enable_llm_judge: bool = Field(
        default=False,
        description="是否启用现有流式入口的 Judge；普通入口仍不自动调用"
    )
    llm_judge_model_id: Optional[str] = None
    llm_judge_temperature: float = Field(default=0.1, ge=0, le=2)

    @property
    def smart_llm_model(self) -> str:
        """Map the native role selector to the one configured BI model."""
        return self.llm_model_id

    @property
    def smart_llm_provider(self) -> str:
        return self.llm_provider

    @property
    def smart_token_limit(self) -> int:
        return self.report_max_tokens

    @property
    def total_words(self) -> int:
        return self.report_total_words

    @property
    def report_format(self) -> str:
        return "apa"

    @property
    def language(self) -> str:
        return "Chinese"

    @property
    def strategic_llm_model(self) -> str:
        """Native strategic/smart branches share the fixed BI model."""
        return self.llm_model_id

    @property
    def strategic_llm_provider(self) -> str:
        return self.llm_provider

    @property
    def enable_web(self) -> bool:
        """ResearchConductor uses this for both initial and follow-up searches."""
        return self.search_scope != SearchScope.BI_ONLY

    @field_validator("search_api", "search_scope", "enable_rag", "mcp_strategy",
                     "enable_camel_review", "enable_llm_judge", "enable_gpt_review", mode="before")
    @classmethod
    def normalize_typed_values(cls, value: Any) -> Any:
        # Only typed switches/enums are normalized. Model IDs and keys stay strings.
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("evidence_summary_length", mode="before")
    @classmethod
    def normalize_evidence_length(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @classmethod
    def from_env(cls, overrides: Optional[dict[str, Any]] = None) -> "Configuration":
        """从环境变量创建配置对象"""
        raw_values: dict[str, Any] = {}

        # GPT Config._set_attributes converts LLM_KWARGS into cfg.llm_kwargs
        # before either completion or bind_tools uses it. Keep BI's explicit
        # override precedence, and use the exact native dict conversion.
        llm_kwargs_env = os.getenv("LLM_KWARGS")
        if llm_kwargs_env is not None and (overrides or {}).get("llm_kwargs") is None:
            from src.agent.gpt_mcp.config_value import Config as NativeConfig
            raw_values["llm_kwargs"] = NativeConfig.convert_env_value("LLM_KWARGS", llm_kwargs_env, dict)

        # 加载环境变量
        env_mappings = {
            "llm_provider": os.getenv("LLM_PROVIDER"),
            "dashscope_api_key": os.getenv("DASHSCOPE_API_KEY"),
            "openai_api_key": os.getenv("OPENAI_API_KEY"),
            "openai_base_url": os.getenv("OPENAI_BASE_URL"),
            "llm_model_id": os.getenv("LLM_MODEL_ID"),
            "llm_max_attempts": os.getenv("LLM_MAX_ATTEMPTS"),
            "llm_base_url": os.getenv("LLM_BASE_URL"),
            "strategic_token_limit": os.getenv("STRATEGIC_TOKEN_LIMIT"),
            "temperature": os.getenv("TEMPERATURE"),
            "agent_role": os.getenv("AGENT_ROLE"),
            "search_api": os.getenv("SEARCH_API"),
            "user_agent": os.getenv("USER_AGENT"),
            "enable_rag": os.getenv("ENABLE_RAG"),
            "rag_top_k": os.getenv("RAG_TOP_K"),
            "enable_camel_review": os.getenv("ENABLE_CAMEL_REVIEW"),
            "camel_max_rounds": os.getenv("CAMEL_MAX_ROUNDS"),
            "enable_llm_judge": os.getenv("ENABLE_LLM_JUDGE"),
            "llm_judge_model_id": os.getenv("LLM_JUDGE_MODEL_ID"),
            "llm_judge_temperature": os.getenv("LLM_JUDGE_TEMPERATURE"),
            "max_iterations": os.getenv("MAX_ITERATIONS"),
            "mcp_strategy": os.getenv("MCP_STRATEGY"),
            "enable_gpt_review": os.getenv("ENABLE_GPT_REVIEW"),
            "max_draft_revisions": os.getenv("MAX_DRAFT_REVISIONS"),
            "max_search_results_per_query": os.getenv("MAX_SEARCH_RESULTS_PER_QUERY"),
            "context_filter": os.getenv("CONTEXT_FILTER"),
            "context_max_chars": os.getenv("CONTEXT_MAX_CHARS"),
            "evidence_k": os.getenv("EVIDENCE_K"),
            "answer_max_sources": os.getenv("ANSWER_MAX_SOURCES"),
            "evidence_relevance_score_cutoff": os.getenv("EVIDENCE_RELEVANCE_SCORE_CUTOFF"),
            "evidence_summary_length": os.getenv("EVIDENCE_SUMMARY_LENGTH"),
        }
        search_value = (overrides or {}).get("search_api") or env_mappings["search_api"] or cls.model_fields["search_api"].default
        search_backend = str(getattr(search_value, "value", search_value)).strip().lower()
        env_mappings["search_api_key"] = os.getenv({"tavily": "TAVILY_API_KEY", "bing": "BING_API_KEY", "exa": "EXA_API_KEY"}.get(search_backend, "SEARCH_API_KEY"))

        for key, value in env_mappings.items():
            if value is not None:
                # Pydantic parses each field according to its declared type.
                # Invalid values fail explicitly instead of selecting another tool.
                raw_values[key] = value

        if overrides:
            for key, value in overrides.items():
                if value is not None:
                    raw_values[key] = value

        return cls(**raw_values)
