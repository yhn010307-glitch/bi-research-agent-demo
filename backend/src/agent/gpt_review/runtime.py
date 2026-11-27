"""BI session/events adapter around the pinned Editor's unchanged StateGraph.

No new research/planning algorithm: the research node hands off an existing
report, review/revision nodes call the native roles, and native routing ends
the loop. Persistence and readable status messages adapt this to the BI app.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
from types import SimpleNamespace

from src.db import database as db

CATEGORY = "gpt_report_review"


def save_archive(agent, archive):
    content = json.dumps(archive, ensure_ascii=False, allow_nan=False)
    rows = db.get_working_memories(agent.session_id, category=CATEGORY)
    if len(rows) > 1:
        raise ValueError("报告审阅存档不唯一")
    if rows:
        db.update_working_memory(rows[0].memory_id, content=content)
    else:
        db.create_working_memory(f"{agent.session_id}:gpt-review", agent.session_id, CATEGORY, content)


def load_archive(session_id):
    rows = db.get_working_memories(session_id, category=CATEGORY)
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("报告审阅存档不唯一")
    archive = json.loads(rows[0].content)
    if (not isinstance(archive, dict) or archive.get("version") != 1
            or not isinstance(archive.get("initial_report"), str)
            or not isinstance(archive.get("calls"), list)
            or not isinstance(archive.get("state"), dict)):
        raise ValueError("报告审阅存档结构损坏")
    return archive


def summary(archive):
    if archive is None:
        return None
    status = archive["status"]
    messages = {"running": "正在审阅报告...", "accepted": "报告已返回，审阅已认可",
        "limit_reached": "报告已返回；已达到修订上限，仍有修改意见",
        "skipped": "报告已返回；未配置审阅要求，已跳过审阅",
        "failed": "审阅失败，未保存正式报告", "cancelled": "审阅已取消，未保存正式报告"}
    if archive.get("delivery_status") in ("failed", "cancelled"):
        message = "报告未保存；请查看失败或取消记录"
    elif archive.get("delivery_status", "pending") == "pending" and status in ("accepted", "limit_reached", "skipped"):
        message = {"accepted": "审阅已认可，报告待保存",
            "limit_reached": "已达到修订上限，仍有修改意见；当前稿待保存",
            "skipped": "未配置审阅要求，已跳过审阅；报告待保存"}[status]
    else:
        message = messages[status]
    return {"status": status, "message": message,
        "delivery_status": archive.get("delivery_status", "pending"),
        "revision_count": len(archive["draft_history"]) - 1,
        "max_draft_revisions": archive["max_draft_revisions"]}


def summary_event(archive):
    return {"type": "status", "message": summary(archive)["message"]}


def mark_undelivered(agent, status, error):
    archive = getattr(agent, "_gpt_review_archive", None)
    if archive is None or archive.get("delivery_status") == "saved":
        return
    archive["delivery_status"] = status
    archive["delivery_error"] = {"type": type(error).__name__, "message": str(error)}
    try:
        save_archive(agent, archive)
    except Exception:
        logging.getLogger(__name__).exception("Failed to archive undelivered review")


def events(agent, topic, report, custom_prompt):
    """Drive native async updates at synchronous BI generator boundaries.

    No background reviewer thread is added. Closing this generator closes the
    graph before the next role; already-running synchronous HTTP is governed
    by the existing bridge and cannot be interrupted by subscriber disconnect.
    """
    maximum = agent.config.max_draft_revisions
    state = {"task": {"model": agent.config.llm_model_id, "guidelines": custom_prompt,
                     "follow_guidelines": bool(custom_prompt.strip()),
                     "max_draft_revisions": maximum},
        "topic": topic, "sibling_sections": [], "draft": {topic: report},
        "review": None, "revision_notes": "", "draft_revision_count": 0}
    archive = {"version": 1, "status": "running", "delivery_status": "pending",
        "initial_report": report, "state": copy.deepcopy(state), "calls": [],
        "draft_history": [copy.deepcopy(state["draft"])], "max_draft_revisions": maximum}
    agent._gpt_review_archive = archive
    save_archive(agent, archive)
    loop, stream = None, None
    try:
        # Lazy imports keep the disabled ordinary path free of graph startup.
        from .native_editor import NativeEditor
        from .roles import ReviewRoles

        roles = ReviewRoles(agent)
        archive["calls"] = roles.calls

        class ExistingDraft:
            async def run_depth_research(self, draft_state):
                return {"draft": draft_state["draft"]}

        class BoundEditor(NativeEditor):
            def _initialize_agents(self):
                return {"research": ExistingDraft(),
                        "reviewer": SimpleNamespace(run=roles.review),
                        "reviser": SimpleNamespace(run=roles.revise)}

        graph = BoundEditor()._create_workflow().compile()
        # Derived only from the native finite loop length; do not accidentally
        # hit LangGraph's default 25 before an explicitly configured ceiling.
        stream = graph.astream(state, stream_mode="updates",
            config={"recursion_limit": max(25, 2 * maximum + 4)})
        loop = asyncio.new_event_loop()
        yield {"type": "status", "message": "初稿已完成，准备按写作要求审阅..."}
        while True:
            try:
                update = loop.run_until_complete(anext(stream))
            except StopAsyncIteration:
                break
            for node, patch in update.items():
                state.update(patch)
                archive["state"] = copy.deepcopy(state)
                if node == "reviser":
                    archive["draft_history"].append(copy.deepcopy(state["draft"]))
                save_archive(agent, archive)
                if node == "researcher":
                    message = "正在审阅报告..."
                elif node == "reviser":
                    message = "修订稿已生成，正在重新审阅..."
                elif state["review"] is not None and state["draft_revision_count"] <= maximum:
                    message = f"正在根据第{state['draft_revision_count']}轮审阅意见修订..."
                else:
                    message = "审阅处理结束，正在整理最终报告..."
                yield {"type": "status", "message": message}
        last = roles.calls[-1]
        if last["status"] == "skipped":
            archive["status"] = "skipped"
        elif state["review"] is None and last["status"] == "accepted":
            archive["status"] = "accepted"
        elif state["review"] is not None and state["draft_revision_count"] > maximum:
            archive["status"] = "limit_reached"
        else:
            raise ValueError("审阅流程未返回可解释的停止状态")
        draft = state["draft"]
        # publisher.py::generate_layout extracts dict values then joins them.
        final_report = "\n\n".join(draft.values()) if isinstance(draft, dict) else draft
        if not isinstance(final_report, str) or not final_report.strip():
            raise ValueError("修订角色未返回报告正文")
        return final_report
    except (GeneratorExit, asyncio.CancelledError):
        archive["status"] = "cancelled"
        raise
    except BaseException as exc:
        archive["status"] = "failed"
        archive["error"] = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        try:
            if stream is not None and loop is not None:
                loop.run_until_complete(stream.aclose())
                loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            if loop is not None:
                loop.close()
            save_archive(agent, archive)
