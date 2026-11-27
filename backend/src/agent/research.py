"""BI_Agent - 科研综述智能助手核心调度器."""

from __future__ import annotations

import asyncio
from contextlib import aclosing
import json
import logging
import re
import time
import uuid
from typing import Any, AsyncIterator, Iterator, Optional

import dashscope
from dashscope import Generation

from src.agent.openai_client import OpenAIClient, build_client

# CAMEL 双 Agent 评审模块（S11.沙箱-5+6 生产集成）
from src.agent.camel.refinement import refine_with_camel_stream
from src.agent.camel.reviewer import Reviewer, build_citation_groundtruth
from src.agent.camel.author import Author
from src.db.database import create_camel_review_trace, update_report as db_update_report, upsert_judge_score

# LLM Judge 模块（方向 A v3.0：生成完立即评估，实时反馈质量）
from src.agent.evaluation.llm_judge import LLMJudge

# 使用标准 logging 模块（与 Stage 4 一致）
logger = logging.getLogger(__name__)

# 添加 backend 目录到 Python 路径（供 uvicorn 和直接运行使用）
import sys
import os
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # backend/src/agent -> backend
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)

# 使用 src. 前缀导入（PyCharm 需要将 backend/ 标记为 Sources Root）
# 或者通过 sys.path.insert(0, 'backend/') 自动解决
from src.agent.config import Configuration
from src.agent.pricing import calc_cost_cny
from src.db.database import (
    create_session,
    create_task,
    create_tool_call,
    create_report,
    build_section_index,
    update_session_status,
    update_task_status,
    init_db,
    create_research_memory,
    create_working_memory,
    update_session_tokens,
)
from src.db.models import (
    IntentAnalysis,
    Literature,
    Outline,
    Section,
    SummaryState,
    SummaryStateOutput,
    TodoItem,
    TripleExtraction,
)
from src.agent.prompts import (
    get_current_date,
    intent_analysis_prompt,
    outline_generation_prompt,
    report_generation_prompt,
    section_generation_prompt,
    section_revise_prompt,
    title_candidates_prompt,
    title_only_revise_prompt,
    paragraph_replace_prompt,
    paragraph_fusion_prompt,
    paragraph_unified_prompt,
    todo_planner_prompt,
    triple_extraction_prompt,
)
from src.agent.retry import retry_with_backoff, is_retryable_error
from src.services.search import search_web, search_rag
from src.services.rag_client import RetrievalResponse, RetrievalStatus, TaskType


# 用户友好的错误消息映射
ERROR_MESSAGES = {
    "api_key": "AI 服务配置错误，请检查 API Key 是否正确设置",
    "network": "网络连接失败，请检查网络环境后重试",
    "timeout": "请求超时，请稍后重试",
    "rate_limit": "请求过于频繁，请稍后重试",
    "invalid_request": "请求参数错误，请检查输入内容",
    "server_error": "AI 服务暂时不可用，请稍后重试",
    "unknown": "发生未知错误，请稍后重试",
}


def get_user_friendly_error(error: Exception) -> str:
    """将技术错误转换为用户友好的错误消息

    Args:
        error: 原始异常

    Returns:
        用户友好的错误消息
    """
    error_str = str(error).lower()

    # API Key 错误
    if any(kw in error_str for kw in ["api key", "apikey", "authentication", "unauthorized", "invalid token"]):
        return ERROR_MESSAGES["api_key"]

    # 网络错误
    if any(kw in error_str for kw in ["connection", "network", "proxy", "remote end closed", "unable to connect"]):
        return ERROR_MESSAGES["network"]

    # 超时错误
    if any(kw in error_str for kw in ["timeout", "timed out", "deadline"]):
        return ERROR_MESSAGES["timeout"]

    # 限流错误
    if any(kw in error_str for kw in ["rate limit", "throttle", "too many requests", "429"]):
        return ERROR_MESSAGES["rate_limit"]

    # 无效请求
    if any(kw in error_str for kw in ["invalid", "bad request", "400", "validation"]):
        return ERROR_MESSAGES["invalid_request"]

    # 服务器错误
    if any(kw in error_str for kw in ["server error", "500", "internal error", "service unavailable"]):
        return ERROR_MESSAGES["server_error"]

    # 默认错误
    return ERROR_MESSAGES["unknown"]


class BIResearchAgent:
    """科研综述智能助手核心调度器"""

    def __init__(self, config: Configuration | None = None, session_id: str | None = None,
                 *, agent=None, role=None, parent_query: str = "", source_urls: list[str] | None = None) -> None:
        """初始化调度器"""
        self.config = config or Configuration.from_env()
        # GPTResearcher.__init__: agent/role are independent of cfg.agent_role.
        self.agent = agent
        self.role = role
        self.parent_query = parent_query
        # GPTResearcher.source_urls is request input, independent of LLM config.
        self.source_urls = list(source_urls or [])

        # Provider keys remain instance-local; transports receive them explicitly.
        # 会话 ID
        self.session_id = session_id or str(uuid.uuid4())
        self._source_session_id = session_id or ""
        self._db_initialized = False

        # SSE 重试回调（用于推送重试状态到前端）
        self._llm_retry_callback = None
        # SSE token 回调（用于推送 token 统计到前端）
        self._llm_token_callback = None

        # OpenAI 兼容接口客户端（qwen3.6-plus 等新型号需要）
        self._openai_client: OpenAIClient | None = None
        client = build_client(self.config)
        if client is not None:
            self._openai_client = client

    def set_llm_retry_callback(self, callback: callable) -> None:
        """设置 LLM 重试回调函数.

        Args:
            callback: 签名为 (attempt, max_retries, error_msg) -> None
        """
        self._llm_retry_callback = callback

    def set_llm_token_callback(self, callback: callable) -> None:
        """设置 LLM token 统计回调函数.

        Args:
            callback: 签名为 (input_tokens, output_tokens, cost_usd) -> None
        """
        self._llm_token_callback = callback

    def _ensure_db_init(self) -> None:
        """确保数据库已初始化"""
        if not self._db_initialized:
            init_db()
            self._db_initialized = True

    def _ensure_agent_role(self, topic):
        """Run the pinned selector when either native identity field is missing."""
        if not (getattr(self, "agent", None) and getattr(self, "role", None)):
            from src.agent.gpt_agent_creator import choose_agent
            self.agent, self.role = asyncio.run(choose_agent(
                query=topic,
                cfg=self.config,
                parent_query=getattr(self, "parent_query", ""),
                _bi_researcher=self,
            ))
        return self.agent, self.role

    def _call_llm(self, prompt: str, system: str = "", retry_callback=None, token_callback=None,
                  *, temperature: float | None = None, max_tokens: int | None = None,
                  stream: bool = False, **request_options) -> tuple[str, dict]:
        """GPT Researcher create_chat_completion boundary, with session callbacks."""
        from src.agent.llm_gateway import build_gateway
        observer = getattr(self, "_report_stream_observer", None) if stream else None
        # Check closure before DB/gateway setup and, in particular, before a
        # native fallback can send its next request. No HTTP is cancelled here.
        report_attempt = observer.start() if observer is not None else None
        self._ensure_db_init()
        standalone = self._ensure_usage_session()
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        logical_call_id = uuid.uuid4().hex
        attempt_usage = {}
        def capture(usage):
            attempt_usage.clear()
            attempt_usage.update(usage)
            self._record_model_usage(self.config.llm_model_id, usage, token_callback)
        def record(info):
            error = info.get("error")
            create_tool_call(session_id=self.session_id, tool_name="llm",
                tool_params={"model": self.config.llm_model_id, "prompt_length": len(prompt),
                             "attempt": info["attempt"], **attempt_usage},
                tool_result={"outcome": "interrupted", "provider_dispatch": "unknown"}
                            if info.get("outcome") == "interrupted" else None,
                success=error is None, error_message=str(error) if error else None,
                duration_ms=info.get("duration_ms"), logical_call_id=logical_call_id,
                attempt_number=info["attempt"])
            attempt_usage.clear()
            callback = retry_callback or self._llm_retry_callback
            if callback and (info.get("retry") or (not error and info["attempt"] > 1)):
                callback(info["attempt"], info["max_attempts"], str(error) if error else "Retry succeeded")
        try:
            gateway = build_gateway(self.config, transport=self._openai_client,
                                    usage_callback=capture, attempt_callback=record)
            options = {}
            if temperature is not None:
                options["temperature"] = temperature
            if max_tokens is not None:
                options["max_tokens"] = max_tokens
            options.update(request_options)
            if stream:
                # GPT 3582a684 actions/report_generation.py:generate_report
                # uses stream=True. GenericLLMProvider.stream_response sends
                # accumulated paragraphs at newlines and returns the unchanged
                # full response. The observer is only a display side channel.
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    pass
                else:
                    raise RuntimeError("同步研究写作须在线程中执行，不能嵌套事件循环")
                async def collect_report():
                    from src.agent.llm_gateway import LLMResponseError
                    parts = []
                    paragraph = ""
                    async with aclosing(gateway.stream(messages, **options)) as response_stream:
                        async for content in response_stream:
                            parts.append(content)
                            paragraph += content
                            if "\n" in paragraph:
                                if observer is not None:
                                    observer.chunk(report_attempt, paragraph)
                                paragraph = ""
                    if paragraph and observer is not None:
                        observer.chunk(report_attempt, paragraph)
                    metadata = getattr(gateway.transport, "last_response_metadata", {})
                    # GPT GenericLLMProvider permits normally exhausted text
                    # streams whose provider omits optional finish metadata.
                    # Explicit truncation/filter/tool endings still cannot be
                    # saved as a complete BI research report.
                    if metadata.get("finish_reason") not in (None, "stop"):
                        raise LLMResponseError("报告流未正常完成，不能保存为完整报告")
                    return "".join(parts), dict(gateway.last_usage)
                started = time.perf_counter()
                try:
                    response = asyncio.run(collect_report())
                except BaseException as exc:
                    duration_ms = max(0, int((time.perf_counter() - started) * 1000))
                    record({"attempt": 1, "max_attempts": 1, "error": exc, "retry": False,
                            "duration_ms": duration_ms,
                            "outcome": "interrupted" if not isinstance(exc, Exception) else None})
                    raise
                else:
                    duration_ms = max(0, int((time.perf_counter() - started) * 1000))
                    record({"attempt": 1, "max_attempts": 1, "retry": False,
                            "duration_ms": duration_ms})
            else:
                response = gateway.call(messages, **options)
        except BaseException as exc:
            if observer is not None:
                observer.reset(report_attempt)
            if standalone:
                update_session_status(self.session_id, "failed", str(exc))
            raise
        if standalone:
            update_session_status(self.session_id, "completed")
        return response

    def _ensure_usage_session(self):
        """Keep legacy standalone editing calls out of orphan tool/token records."""
        from src.db.database import get_session_by_id
        if not getattr(self, "_usage_session_checked", False):
            self._standalone_model_session = get_session_by_id(self.session_id) is None
            if self._standalone_model_session:
                create_session(self.session_id, "独立文本编辑", self.config.search_scope)
                update_session_status(self.session_id, "running")
            self._usage_session_checked = True
        return self._standalone_model_session

    def _record_model_usage(self, model_id: str, usage: dict, token_callback=None) -> None:
        """Persist provider usage once; costs remain explicitly local estimates."""
        self._ensure_db_init()
        self._ensure_usage_session()
        cost_usd = round(calc_cost_cny(input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"], model_id=model_id) * 0.14, 6)
        update_session_tokens(self.session_id, usage["input_tokens"], usage["output_tokens"], cost_usd)
        callbacks = [token_callback, getattr(self, "_llm_token_callback", None)]
        seen = set()
        for callback in callbacks:
            if callback and id(callback) not in seen:
                seen.add(id(callback))
                callback(usage["input_tokens"], usage["output_tokens"], cost_usd)

    def _call_llm_json(self, prompt: str, system: str = "", *, recover_object: bool = False) -> dict:
        from src.agent.llm_gateway import LLMResponseError, parse_json_response
        response_text, _ = self._call_llm(prompt, system)
        try:
            try:
                return parse_json_response(response_text, expected_type=dict)
            except LLMResponseError as exc:
                if not recover_object or not isinstance(exc.__cause__, json.JSONDecodeError):
                    raise
                # GPT Researcher 3582 actions/agent_creator.py::extract_json_with_regex.
                # Extract a complete object; keep other callers and object syntax strict.
                json_match = re.search(r"{.*}", response_text, re.DOTALL)
                if not json_match:
                    raise
                return parse_json_response(json_match.group(0), expected_type=dict)
        except ValueError as exc:
            if getattr(self, "_standalone_model_session", False):
                update_session_status(self.session_id, "failed", str(exc))
            raise

    def _call_llm_json_array(self, prompt: str, system: str = "") -> list:
        from src.agent.llm_gateway import parse_json_response
        response_text, _ = self._call_llm(prompt, system)
        try:
            return parse_json_response(response_text, expected_type=list)
        except ValueError as exc:
            if getattr(self, "_standalone_model_session", False):
                update_session_status(self.session_id, "failed", str(exc))
            raise

    def _search_with_retry(self, func: callable, name: str, *args, **kwargs) -> Any:
        """搜索服务包装器（带重试）

        Args:
            func: 搜索函数
            name: 搜索名称（用于日志）
            *args, **kwargs: 函数参数

        Returns:
            搜索结果
        """
        max_retries = 2
        initial_delay = 1.0
        backoff_factor = 2.0

        last_exception = None
        for attempt in range(max_retries + 1):
            try:
                result = func(*args, **kwargs)
                if attempt > 0:
                    logger.info(f"[{name}] Retry succeeded on attempt {attempt + 1}")
                    if self._llm_retry_callback:
                        self._llm_retry_callback(attempt, max_retries, f"{name} succeeded")
                return result
            except Exception as e:
                last_exception = e
                if attempt >= max_retries:
                    logger.error(f"[{name}] All {max_retries} retries exhausted: {e}")
                    raise

                delay = initial_delay * (backoff_factor ** attempt)
                logger.warning(
                    f"[{name}] Attempt {attempt + 1}/{max_retries + 1} failed: {e}. "
                    f"Retrying in {delay:.1f}s..."
                )
                if self._llm_retry_callback:
                    self._llm_retry_callback(attempt + 1, max_retries, str(e))
                time.sleep(delay)

        if last_exception:
            raise last_exception
        raise RuntimeError(f"{name} failed unexpectedly")

    def _search_rag(
        self,
        query: str,
        top_k: int = 5,
        task_type: TaskType = TaskType.EVIDENCE_LOOKUP,
    ) -> RetrievalResponse:
        """RAG 检索（只返回 BI_Reasearch 的公开合同）。"""
        return self._search_with_retry(
            lambda q, k, kind: search_rag(q, top_k=k, task_type=kind),
            "RAG",
            query,
            top_k,
            task_type,
        )

    @staticmethod
    def _rag_tool_result(response: RetrievalResponse) -> dict[str, Any]:
        return {
            "status": response.status.value,
            "count": len(response.results),
            "route": response.route.value if response.route else None,
            "corpus_version": response.corpus_version,
            "error_code": response.error_code,
        }

    def _search_web(self, query: str, max_results: int = 5):
        return search_web(query, max_results=max_results, backend=self.config.search_api.value,
                          api_key=self.config.search_api_key)

    def _serialize_todo(self, task: TodoItem) -> dict[str, Any]:
        """序列化 TODO 项"""
        return {
            "id": task.id,
            "title": task.title,
            "intent": task.intent,
            "query": task.query,
            "status": task.status,
            "summary": task.summary,
            "sources_summary": task.sources_summary,
            "evidence_context_ids": task.evidence_context_ids,
        }

    def _serialize_outline(self, outline: Outline) -> dict[str, Any]:
        """序列化大纲"""
        return {
            "title": outline.title,
            "sections": [
                {
                    "id": s.id,
                    "title": s.title,
                    "description": s.description,
                    "order": s.order,
                    "status": s.status,
                    "content": s.content,
                }
                for s in outline.sections
            ],
        }

    def run(self, topic: str, *, custom_prompt: str = "") -> SummaryStateOutput:
        """Consume the same research core used by SSE; preserve legacy no-review default."""
        from src.agent.research_runtime import ResearchRuntime
        for _ in ResearchRuntime(self).events(topic, optional_review=False, custom_prompt=custom_prompt):
            pass
        return self._last_result

    def _retrieve_sources(self, query, task_type=TaskType.EVIDENCE_LOOKUP):
        key = (query.strip().casefold(), task_type.value)
        if key in self._search_cache:
            return self._search_cache[key]
        rag, web = None, None
        if self.config.enable_rag and self.config.search_scope != "web_only":
            started = time.perf_counter()
            try:
                rag = self._search_rag(query, top_k=self.config.rag_top_k, task_type=task_type)
            except Exception as exc:
                rag = RetrievalResponse.error(query=query, error_code="RAG_CLIENT_ERROR", message=str(exc))
            duration_ms = max(0, int((time.perf_counter() - started) * 1000))
            self._source_statuses.append({"tool": "rag", "status": rag.status.value, "error": rag.error_code})
            create_tool_call(session_id=self.session_id, tool_name="rag", tool_params={"query": query},
                             tool_result=self._rag_tool_result(rag),
                             success=rag.status in (RetrievalStatus.OK, RetrievalStatus.NO_EVIDENCE), error_message=rag.message,
                             duration_ms=duration_ms)
        web_cache = getattr(self, "_web_search_cache", {})
        self._web_search_cache = web_cache
        web_key = query.strip().casefold()
        if self.config.enable_web and web_key in web_cache:
            web = web_cache[web_key]
        elif self.config.enable_web:
            started = time.perf_counter()
            try:
                web = self._search_web(query, self.config.max_search_results_per_query)
                if not isinstance(web, dict) or not isinstance(web.get("results"), list):
                    raise ValueError("Web tool returned an invalid result contract")
                web.setdefault("status", "ok" if web["results"] else "no_evidence")
            except Exception as exc:
                web = {"results": [], "status": "unavailable" if isinstance(exc, TimeoutError) else "error", "error": str(exc)}
            duration_ms = max(0, int((time.perf_counter() - started) * 1000))
            self._source_statuses.append({"tool": "web", "status": web["status"], "error": web.get("error")})
            create_tool_call(session_id=self.session_id, tool_name="web", tool_params={"query": query},
                             tool_result={"status": web["status"], "count": len(web["results"])},
                             success=web["status"] in ("ok", "no_evidence"), error_message=web.get("error"),
                             duration_ms=duration_ms)
            web_cache[web_key] = web
        self._search_cache[key] = rag, web
        return rag, web

    def _prepared_web(self, web):
        if web is not None and not web.get("_content_prepared"):
            prepared = self.context_manager.prepare_web_results(web)
            web.clear()
            web.update(prepared)
            web["_content_prepared"] = True
            for item in web.get("results", []):
                observation = item.get("_fetch_observation", {})
                if observation.get("mode") == "fetch":
                    usable = observation["usable_body"]
                    create_tool_call(session_id=self.session_id, tool_name="web_page",
                        tool_params={"url": item.get("url")},
                        tool_result={"fetch_status": item.get("fetch_status"),
                                     "usable_body": usable,
                                     "body_characters": observation["body_characters"]},
                        duration_ms=observation["duration_ms"], success=usable,
                        error_message=None if usable else (item.get("fetch_error") or "No usable page body"))
                if item.get("fetch_status") in ("error", "unavailable"):
                    self._source_statuses.append({"tool": "web_content", "status": item["fetch_status"],
                                                  "error": item.get("fetch_error")})
        return web

    def _accept_sources(self, rag, web):
        prepared = self._prepared_web(web)
        self.context_manager.add_search_results(rag, prepared)
        return self._build_literatures_from_search(rag, prepared)

    def _combine_with_quality_aware(self, rag_results, web_results, query: str) -> str:
        from src.agent.context_manager import ContextManager
        manager = ContextManager(getattr(self, "config", None))
        manager.add_search_results(rag_results, web_results)
        return manager.get_context(query)

    def run_stream(self, topic: str, *, custom_prompt: str = "") -> Iterator[dict[str, Any]]:
        from src.agent.research_runtime import ResearchRuntime
        try:
            yield from ResearchRuntime(self).events(topic, custom_prompt=custom_prompt)
        except Exception as exc:
            yield {"type": "error", "detail": str(exc), "message": str(exc)}
            yield {"type": "done"}

    def _review_report(self, topic, report, literatures):
        if getattr(getattr(self, "evidence_session", None), "schema_version", 1) == 3:
            if self.config.enable_camel_review or self.config.enable_llm_judge:
                yield {"type": "review_skipped", "message": "原生 GPT 报告保留原文；旧在线评审链不适用于此版本"}
            return report, None
        from src.agent.report_generator import finalize_report
        from src.agent.llm_gateway import usage_recording
        if self.config.enable_camel_review:
            citations = [{"citations": {str(index): {"title": lit.title,
                "excerpt": lit.abstract or "", "evidence_id": lit.evidence_id,
                "corpus_version": lit.corpus_version}}} for index, lit in enumerate(literatures, 1)]
            try:
                review = iter(refine_with_camel_stream(report=report, topic=topic, extractions=citations,
                        config=self.config, max_rounds=self.config.camel_max_rounds, session_id=self.session_id))
                sentinel = object()
                while True:
                    with usage_recording(self._record_model_usage):
                        event = next(review, sentinel)
                    if event is sentinel:
                        break
                    if event.get("type") == "final_report":
                        candidate = event.get("report") or report
                        validated = finalize_report(candidate, literatures)
                        state = getattr(self, "evidence_session", None)
                        if state is not None:
                            from src.agent.report_structure import validate_section_report
                            validate_section_report(validated, state.section_runs, state.reference_registry)
                        report = validated
                        self._raw_report = candidate
                    else:
                        yield event
            except Exception as exc:
                yield {"type": "camel_review_fallback", "reason": str(exc), "message": "审稿失败，保留已有报告"}
        result = None
        if self.config.enable_llm_judge:
            try:
                with usage_recording(self._record_model_usage):
                    result = LLMJudge(config=self.config).judge(report=report, topic=topic,
                        citation_groundtruth=self._build_evidence_groundtruth(literatures))
                fields = ("correctness", "clarity", "relevance", "completeness", "citation",
                          "weighted_total", "verdict", "issues", "reasoning", "judge_status", "prompt_version")
                yield {"type": "judge_result", **{key: getattr(result, key, None) for key in fields}}
            except Exception as exc:
                yield {"type": "judge_result", "judge_status": "failed", "verdict": "UNKNOWN",
                       "weighted_total": None, "error": str(exc)}
        return report, result

    def _analyze_intent(self, topic: str) -> IntentAnalysis:
        """意图解析"""
        prompt = intent_analysis_prompt.format(topic=topic)
        result = self._call_llm_json(prompt, recover_object=True)
        if any(not isinstance(result.get(key), list) or any(not isinstance(item, str) for item in result[key])
               for key in ("entities", "keywords")):
            raise ValueError("意图分析 entities/keywords 必须为文本列表")
        return IntentAnalysis(
            topic=topic,
            entities=result.get("entities", []),
            time_range=result.get("time_range"),
            research_type=result.get("research_type"),
            keywords=result.get("keywords", []),
        )

    def _plan_todos(self, topic: str, intent: IntentAnalysis, search_results=None) -> list[TodoItem]:
        from src.agent.gpt_query_processing import plan_research_outline
        # GPT ResearchConductor.plan_research fetches only for None. Supplied
        # empty results are reusable context, not a request to search again.
        if search_results is None:
            search_results = self._retrieve_sources(topic, TaskType.EVIDENCE_LOOKUP)
        if isinstance(search_results, tuple):
            rag, web = search_results
            # BI's two source transports retain their public original fields;
            # the native planner consumes the resulting plain search records.
            planning_context = []
            if rag is not None:
                planning_context.extend(rag.to_dict()["results"])
            if web is not None:
                planning_context.extend(web["results"])
        else:
            planning_context = search_results
        queries = asyncio.run(plan_research_outline(
            query=topic,
            search_results=planning_context,
            agent_role_prompt=getattr(self, "role", None),
            cfg=self.config,
            parent_query=getattr(self, "parent_query", ""),
            report_type="research_report",
            _bi_researcher=self,
        ))
        # Titles are a deterministic UI projection, not a second model schema.
        # Native normalization deliberately neither deduplicates nor truncates.
        return [TodoItem(id=index, title=query, intent="", query=query)
                for index, query in enumerate(queries, 1)]

    def _generate_outline(self, topic, intent, extractions):
        prompt = outline_generation_prompt.format(topic=topic,
            intent_analysis=f"实体: {', '.join(intent.entities)}",
            extractions="\n".join(f"问题: {e.question}\n来源材料: {e.context}" for e in extractions)
                        + "\n\n来源材料:\n" + self.context)
        result = self._call_llm_json(prompt)
        if not isinstance(result.get("title"), str) or not isinstance(result.get("sections"), list) or not result["sections"]:
            raise ValueError("大纲必须包含标题和非空章节")
        # Apply STORM's outline cleanup to the locally displayed root too.
        # Upstream keeps node names separate from content citation counting;
        # a model-generated report title must not add source use or structure.
        report_title = re.sub(r"\[.*?\]", "", result["title"]).strip()
        if not report_title or "\n" in report_title or "\r" in report_title or report_title.startswith("#") \
                or report_title.casefold() in {"参考文献", "references", "sources", "bibliography"}:
            raise ValueError("大纲总标题不是有效的报告标题")
        sections = []
        for index, section in enumerate(result["sections"], 1):
            if not isinstance(section, dict) or not isinstance(section.get("title"), str) or not section["title"].strip():
                raise ValueError("大纲章节缺少标题")
            # STORM utils.clean_up_outline removes bracketed citations before
            # titles enter retrieval and article assembly. Keep this cleanup
            # inside the existing structured-outline adapter.
            title = re.sub(r"\[.*?\]", "", section["title"]).strip()
            if not title or "\n" in title or "\r" in title or title.startswith("#") or title.casefold() in {
                    "参考文献", "references", "sources", "bibliography"} or any(s.title == title for s in sections):
                raise ValueError("大纲章节标题重复或不是有效的正文标题")
            description = section.get("description")
            if description is not None and not isinstance(description, str):
                raise ValueError("章节描述必须为文本")
            if description is not None:
                description = re.sub(r"\[.*?\]", "", description)
            sections.append(Section(id=index, title=title, description=description, order=index))
        return Outline(title=report_title, sections=sections)

    @staticmethod
    def _build_evidence_groundtruth(literatures):
        lines = []
        for index, literature in enumerate(literatures, 1):
            original = literature.raw_content or literature.abstract
            if not original:
                continue
            citation = literature.evidence_citation or literature.to_reference_string()
            lines.append(f"[{index}] {citation}\n证据片段: {original}")
        return "\n".join(lines) or "（本次没有可用来源证据）"

    def _build_literatures_from_search(
        self,
        rag_results: RetrievalResponse | None = None,
        web_results: dict = None,
    ) -> list[Literature]:
        """
        从检索结果（RAG + 网络搜索）构建 Literature 对象列表。
        提取作者/年份/期刊/DOI 等元数据，用于生成真实参考文献。

        Args:
            rag_results: RAG 检索结果（含 metadata）
            web_results: 网络搜索结果

        Returns:
            Literature 对象列表
        """
        literatures = []

        # 1. Only an OK contract response may become RAG literature/evidence.
        if rag_results and rag_results.status is RetrievalStatus.OK:
            for evidence in rag_results.results:
                citation = evidence.citation
                lit = Literature(
                    id=citation.evidence_id,
                    title=citation.title,
                    author=", ".join(citation.authors) or None,
                    year=str(citation.year) if citation.year else None,
                    doi=citation.doi,
                    abstract=evidence.content,
                    raw_content=evidence.content,
                    source="BI_Research 知识库",
                    source_type="rag",
                    score=evidence.score,
                    score_kind=evidence.score_kind,
                    evidence_id=citation.evidence_id,
                    paper_id=citation.paper_id,
                    pdf_page_start=citation.pdf_page_start,
                    pdf_page_end=citation.pdf_page_end,
                    section_title=citation.section_title,
                    corpus_version=rag_results.corpus_version,
                    evidence_citation=citation.format(),
                )
                literatures.append(lit)

        # 2. 从学术搜索结果提取（Semantic Scholar / CrossRef 返回完整元数据）
        if web_results:
            for r in web_results.get("results", []):
                if r.get("requires_scraping") is not False or not r.get("raw_content") or not r.get("url"):
                    continue
                source_type = r.get("source_type", "web")

                # 构建 Literature ID
                paper_doi = r.get("doi")
                if paper_doi:
                    lit_id = paper_doi
                else:
                    lit_id = r["url"]

                # 来源名称（学术来源优先级高）
                if source_type == "academic" or r.get("source") in ("Semantic Scholar", "CrossRef"):
                    source_name = r.get("journal") or r.get("source") or "学术数据库"
                else:
                    source_name = self._parse_source_name(r.get("url", ""))

                lit = Literature(
                    id=lit_id,
                    title=r.get("title", "未知标题"),
                    author=r.get("author"),      # Semantic Scholar 已返回完整作者字符串
                    year=str(r.get("year")) if r.get("year") else None,
                    journal=r.get("journal"),     # CrossRef 已补充
                    volume=r.get("volume"),
                    issue=r.get("issue"),
                    pages=r.get("pages"),
                    doi=paper_doi,
                    source=source_name,
                    url=r.get("url", ""),
                    abstract=r["raw_content"],
                    raw_content=r["raw_content"],
                    source_type="academic" if source_type == "academic" else "web",
                    score=r.get("score"),
                    score_kind=r.get("score_kind"),
                )
                literatures.append(lit)

        return literatures

    def _parse_author_from_title(self, title: str) -> str:
        """从标题尝试解析作者（返回第一作者，或 None）"""
        import re as _re
        if not title:
            return None
        # 匹配常见格式：van Dyck CH et al / Smith JA / Li H, et al
        patterns = [
            r'^([A-Z][a-zA-Zà-ÿ]+(?:\s+(?:van|von|der|de|la)?[A-Z][a-zA-Zà-ÿ]+)*)\s+[A-Z]{1,3}\s+et\s+al',
            r'^([A-Z][a-zA-Zà-ÿ]+(?:\s+(?:van|von|der|de|la)?[A-Z][a-zA-Zà-ÿ]+)*)\s+[A-Z]{1,3},?\s+et\s+al',
            r'^([A-Z][a-zA-Z]{1,3})\s+([A-Z][a-zA-Z]+)(?:\s+et\s+al)?,\s+',
        ]
        for p in patterns:
            m = _re.search(p, title)
            if m:
                return m.group(1).strip()
        return None

    def _parse_journal_from_source(self, title: str, snippet: str, url: str) -> str:
        """从 snippet 或 URL 解析期刊名称"""
        import re as _re
        combined = title + " " + snippet + " " + url

        # 常见期刊关键词
        journal_keywords = [
            "New England Journal of Medicine", "NEJM",
            "The Lancet", "JAMA", "JAMA Network",
            "Nature Medicine", "Nature", "Cell",
            "Alzheimer's & Dementia", "Alzheimer Disease",
            "Neurology", "JAMA Neurology", "JAMA Psychiatry",
            "PLOS", "BMJ", "Cochrane",
            "Frontiers in Neurology", "Frontiers in Aging Neuroscience",
            "Scientific Reports", "npj Digital Medicine",
            "Journal of Clinical Investigation", "JCI Insight",
            "Clinical Chemistry",
        ]
        for j in journal_keywords:
            if _re.search(_re.escape(j), combined, _re.IGNORECASE):
                return j
        return None

    def _parse_source_name(self, url: str) -> str:
        """从 URL 解析来源网站名称"""
        if not url:
            return "网络资源"
        import re as _re
        domain = _re.search(r'(?:www\.)?([a-zA-Z0-9\-]+)\.(?:com|org|cn|gov|edu|net)', url)
        if domain:
            name = domain.group(1).capitalize()
            name_map = {"nejm": "NEJM", "nature": "Nature", "lancet": "The Lancet",
                        "sciencedirect": "ScienceDirect", "frontiersin": "Frontiers",
                        "nih": "NIH", "pubmed": "PubMed", "cochrane": "Cochrane Library",
                        "medrxiv": "medRxiv", "biorxiv": "bioRxiv"}
            return name_map.get(name.lower(), name)
        return "网络资源"

    def _generate_report(self, topic, intent, outline, extractions, literatures=None, *, events=False, custom_prompt=""):
        from src.agent.report_generator import ReportGenerator
        writer = ReportGenerator(self)
        return (writer.events if events else writer.write_report)(topic, intent, outline, extractions,
            literatures or [], custom_prompt=custom_prompt)

    def revise_section(self, section_title: str, user_feedback: str, original_content: str = None) -> str:
        return self._revise_from_context(user_feedback, original_content or section_title,
            session_id=getattr(self, "_source_session_id", self.session_id))

    # =============================================================================
    # 章节精细修改方法（基于 HyDE 思想）
    # =============================================================================

    def generate_title_candidates(
        self,
        section_description: str,
        original_title: str = "",
    ) -> list[dict]:
        """
        情况1-分支A：生成多个候选标题（供用户选择）

        Args:
            section_description: 章节描述或内容摘要
            original_title: 原标题（可选）

        Returns:
            [{"title": "标题", "reason": "说明"}, ...]
        """
        prompt = title_candidates_prompt.format(
            section_description=section_description,
            original_title=original_title or "（无原标题）",
        )
        result = self._call_llm_json_array(prompt)
        if isinstance(result, list):
            return result
        return []

    def revise_title_only(self, new_title: str, original_title: str, original_content: str) -> str:
        title = new_title.strip()
        if not title or "\n" in title:
            raise ValueError("新标题必须为非空单行文本")
        if re.search(r"(?m)^#{1,6}\s+", original_content):
            return re.sub(r"(?m)^(#{1,6})[ \t]+[^\n]+", lambda match: match[1] + " " + title, original_content, count=1)
        return "## " + title + "\n\n" + original_content

    def _revision_prompt(self, instruction, original, session_id="", language="zh", history=None, before=""):
        """Product revision: only registered sources in this context are legal."""
        from src.agent.context_manager import select_context
        from src.agent.citation_registry import parse_citation_numbers
        from src.db.database import get_session_detail, get_working_memories, get_evidence_state
        if not instruction.strip() or not original.strip():
            raise ValueError("修订指令和原文不能为空")
        source, base_report, snapshot = original, original, None
        if session_id:
            detail = get_session_detail(session_id)
            if detail is None or detail["report"] is None:
                raise ValueError("研究会话或报告不存在")
            base_report = detail["report"].content or ""
            snapshot = get_evidence_state(session_id)
            materials = [memory.content for memory in get_working_memories(session_id=session_id)
                         if memory.category == "context" and memory.content]
            source = "\n\n".join(materials) or base_report
        if snapshot is not None:
            from src.agent.research_state import load_archive
            state = load_archive(snapshot)
            by_id = {c.id: c for c in state.contexts}
            pages = []
            for row in state.reference_registry:
                for cid in row["context_ids"]:
                    evidence = by_id[cid]
                    native = getattr(state, "schema_version", 1) == 3
                    pages.append({"title": evidence.text.metadata.get("title", "") if native else f"[{row['number']}] {evidence.text.doc.citation}",
                        "url": evidence.text.metadata.get("url") or evidence.text.name,
                        "reference_number": row["number"], "context_id": cid,
                        "raw_content": evidence.context if native else f"Question: {evidence.question}\nOriginal/context material: {evidence.context}"})
            provided = []
            context = select_context(instruction, pages, max_chars=self.config.context_max_chars,
                context_filter=self.config.context_filter, selected_pages=provided)
            registered = {"reference_registry": state.reference_registry,
                          "allowed_numbers": sorted({p["reference_number"] for p in provided})}
            if getattr(state, "schema_version", 1) == 3:
                registered["schema_version"] = 3
        else:
            context = select_context(instruction, [{"title": "Current session material", "url": "session-report",
                                                   "raw_content": source}],
                                     max_chars=self.config.context_max_chars, context_filter=self.config.context_filter)
            # Old records have no structured provenance. Do not expand this
            # revision's authority to every citation elsewhere in the report.
            allowed = parse_citation_numbers(context + "\n" + original)
            reference_lines = "\n".join(line for line in base_report.splitlines()
                if re.match(r"^\[(\d+)\]\s", line) and int(re.match(r"^\[(\d+)\]", line)[1]) in allowed)
            context += "\n" + reference_lines
            registered = context + "\n" + original
        source_rule = ("保留实际来源身份，不将报告书目编号等同于内部登记编号。仅输出修订后的正文。\n"
                       if isinstance(registered, dict) and registered.get("schema_version") == 3 else
                       "保留已有引用身份，禁止新增未登记编号或URL。仅输出修订后的正文。\n")
        prompt = ("仅根据下面当前会话资料和原文执行修订。缺少依据时说明不足，不补造事实、数字或文献。"
                  + source_rule +
                  f"目标语言: {language}\n资料: {context}\n原文: {original}\n前文: {before}\n"
                  f"对话用于理解指令，不作为证据: {self._build_history_summary(history or [])}\n指令: {instruction}")
        return prompt, registered

    @staticmethod
    def _check_revision_sources(revised, original):
        from src.agent.citation_registry import parse_citation_numbers, parse_source_urls, strip_reference_section, validate_registry_citations
        if isinstance(original, dict) and original.get("schema_version") == 3:
            from src.agent.gpt_source_observer import observe_report_sources
            return observe_report_sources(revised, original["reference_registry"])
        if strip_reference_section(revised) != revised.strip():
            raise ValueError("修订只能返回正文，不能夹带参考文献段")
        if isinstance(original, dict):
            validate_registry_citations(revised, original["reference_registry"], original["allowed_numbers"])
            return
        previous, current = parse_citation_numbers(original), parse_citation_numbers(revised)
        old_urls = parse_source_urls(original)
        new_urls = parse_source_urls(revised)
        if not current.issubset(previous) or not new_urls.issubset(old_urls):
            raise ValueError("修订引入了未登记的引用来源")

    def _revise_from_context(self, instruction, original, session_id="", language="zh", history=None, before=""):
        prompt, registered = self._revision_prompt(instruction, original, session_id, language, history, before)
        result, _ = self._call_llm(prompt)
        try:
            self._last_revision_citation_observation = self._check_revision_sources(result, registered)
        except ValueError as exc:
            if getattr(self, "_standalone_model_session", False):
                update_session_status(self.session_id, "failed", str(exc))
            raise
        return result

    async def _stream_revision(self, instruction, original, session_id="", language="zh", history=None):
        from src.agent.llm_gateway import build_gateway
        prompt, registered = self._revision_prompt(instruction, original, session_id, language, history)
        gateway = build_gateway(self.config, transport=self._openai_client,
            usage_callback=lambda usage: self._record_model_usage(self.config.llm_model_id, usage))
        self._ensure_db_init()
        standalone = self._ensure_usage_session()
        parts = []
        try:
            async with aclosing(gateway.stream([{"role": "user", "content": prompt}])) as stream:
                async for token in stream:
                    parts.append(token)
                    yield token
            self._last_revision_citation_observation = self._check_revision_sources("".join(parts), registered)
        except (asyncio.CancelledError, GeneratorExit):
            if standalone:
                update_session_status(self.session_id, "cancelled", "文本修订流在完成前关闭")
            raise
        except Exception as exc:
            if standalone:
                update_session_status(self.session_id, "failed", str(exc))
            raise
        if standalone:
            update_session_status(self.session_id, "completed")

    def _build_history_summary(self, history: list) -> str:
        """从会话历史中提取最近上下文，辅助理解用户意图"""
        if not history:
            return "（无历史会话记录）"
        recent = history[-8:]
        lines = []
        for msg in recent:
            role = "用户" if msg.get("role") == "user" else "AI"
            content = msg.get("content", "") or ""
            if len(content) > 400:
                content = content[:400] + "..."
            content = content.replace("\n", " ").strip()
            if content:
                lines.append(f"- {role}：{content}")
        return "\n".join(lines) if lines else "（无历史会话记录）"

    def revise_paragraph_replace(self, user_question, original_paragraph, session_id="", report_language="en", conversation_history=None):
        return self._revise_from_context(user_question, original_paragraph, session_id, report_language, conversation_history)

    async def revise_paragraph_replace_stream(self, user_question, original_paragraph, session_id="", report_language="en", conversation_history=None):
        async with aclosing(self._stream_revision(user_question, original_paragraph, session_id, report_language, conversation_history)) as stream:
            async for token in stream:
                yield token

    def revise_paragraph_fusion(self, user_question, original_paragraph, session_id="", report_language="en", conversation_history=None):
        return self._revise_from_context(user_question, original_paragraph, session_id, report_language, conversation_history)

    # ============================================================
    # 统一修订接口（Intent-driven single instruction）
    # 前端只发一个 user_instruction，后端自动识别意图并处理
    # ============================================================
    def revise_paragraph_unified(self, user_instruction, target_paragraph, context_before="", session_id=""):
        return self._revise_from_context(user_instruction, target_paragraph, session_id, before=context_before)

    async def revise_paragraph_fusion_stream(self, user_question, original_paragraph, session_id="", report_language="en", conversation_history=None):
        async with aclosing(self._stream_revision(user_question, original_paragraph, session_id, report_language, conversation_history)) as stream:
            async for token in stream:
                yield token
