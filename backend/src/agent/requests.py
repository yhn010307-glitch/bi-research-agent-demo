"""Pure research input contracts: no dotenv, database or model initialization."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from src.agent.config import Configuration, SearchScope

ResearchTopic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
SessionId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class ResearchRequest(BaseModel):
    """Validated input shared by sync, stream and session creation."""

    topic: ResearchTopic
    search_scope: SearchScope = SearchScope.ALL
    custom_prompt: str = ""
    # GPT Researcher 3582a684's explicitly supplied research sources.
    source_urls: list[str] = Field(default_factory=list)


class CreateSessionRequest(ResearchRequest):
    session_id: SessionId


def build_config(payload: ResearchRequest) -> Configuration:
    """Each request receives a fresh configuration with an explicit source policy.

    For all, ENABLE_RAG remains effective. An explicit bi_only/web_only request
    takes precedence over that environment default. Tool enforcement follows in G3.
    """
    overrides = {"search_scope": payload.search_scope}
    if payload.search_scope == SearchScope.BI_ONLY:
        overrides["enable_rag"] = True
    elif payload.search_scope == SearchScope.WEB_ONLY:
        overrides["enable_rag"] = False
    return Configuration.from_env(overrides=overrides)
