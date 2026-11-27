# GPT Researcher 3582a6841fe7dc801e2a34e34ee408641aea9bce, Apache-2.0.
# Two unchanged EditorAgent methods; dependencies supplied by the BI adapter.
from typing import Dict
from langgraph.graph import StateGraph, END
from .memory.draft import DraftState
from .draft_review import (DEFAULT_MAX_DRAFT_REVISIONS, MaxDraftRevisionsExceededError, route_draft_review)

class NativeEditor:
    def _create_workflow(self) -> StateGraph:
        """Create the workflow for the research process."""
        agents = self._initialize_agents()
        workflow = StateGraph(DraftState)

        workflow.add_node("researcher", agents["research"].run_depth_research)
        workflow.add_node("reviewer", agents["reviewer"].run)
        workflow.add_node("reviser", agents["reviser"].run)

        workflow.set_entry_point("researcher")
        workflow.add_edge("researcher", "reviewer")
        workflow.add_edge("reviser", "reviewer")
        workflow.add_conditional_edges(
            "reviewer",
            self._route_draft_review,
            {"accept": END, "revise": "reviser"},
        )

        return workflow

    def _route_draft_review(self, draft: Dict[str, any]) -> str:
        """Route reviewer output; force-accept once the ceiling is passed.

        ``route_draft_review`` raises when max_draft_revisions is exceeded.
        Its own docstring says the edge should force-accept gracefully rather
        than hit LangGraph's recursion_limit, which is what this does.
        """
        task = draft.get("task") or {}
        max_draft_revisions = task.get(
            "max_draft_revisions", DEFAULT_MAX_DRAFT_REVISIONS)
        try:
            return route_draft_review(draft, max_draft_revisions)
        except MaxDraftRevisionsExceededError:
            return "accept"
