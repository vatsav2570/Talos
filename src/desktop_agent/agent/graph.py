"""Assembles the LangGraph StateGraph and provides a task runner."""

from __future__ import annotations

import time
import uuid
from typing import Any

from langgraph.graph import END, START, StateGraph

from ..config import Settings
from ..execution.cancellation import TaskCancelled
from ..runtime import DesktopRuntime
from ..storage.task_repository import TaskRepository
from ..utils.logging import get_logger
from . import router as R
from .nodes import AgentNodes, EventSink
from .planner import Planner
from .state import AgentState, TaskStatus, new_state

log = get_logger("graph")


def build_graph(nodes: AgentNodes):
    g = StateGraph(AgentState)
    for name in (
        "initialize_task",
        "check_cancellation",
        "observe_screen",
        "discover_ui_elements",
        "plan_next_action",
        "ground_action",
        "validate_action",
        "request_approval",
        "preview_action",
        "execute_action",
        "observe_result",
        "verify_action",
        "evaluate_progress",
        "recover_from_error",
        "finish_task",
    ):
        g.add_node(name, nodes.guard(getattr(nodes, name)))

    g.add_edge(START, "initialize_task")
    g.add_conditional_edges("initialize_task", R.after_initialize, ["check_cancellation", "finish_task"])
    g.add_conditional_edges("check_cancellation", R.after_check, ["observe_screen", "finish_task"])
    g.add_edge("observe_screen", "discover_ui_elements")
    g.add_edge("discover_ui_elements", "plan_next_action")
    g.add_conditional_edges(
        "plan_next_action",
        R.after_plan,
        ["ground_action", "verify_action", "recover_from_error", "finish_task"],
    )
    g.add_conditional_edges("ground_action", R.after_ground, ["validate_action", "recover_from_error"])
    g.add_conditional_edges(
        "validate_action", R.after_validate, ["request_approval", "preview_action", "recover_from_error"]
    )
    g.add_conditional_edges("request_approval", R.after_approval, ["preview_action", "recover_from_error"])
    g.add_conditional_edges(
        "preview_action",
        R.after_preview,
        ["execute_action", "request_approval", "recover_from_error", "finish_task"],
    )
    g.add_conditional_edges(
        "execute_action", R.after_execute, ["observe_result", "recover_from_error", "finish_task"]
    )
    g.add_edge("observe_result", "verify_action")
    g.add_conditional_edges(
        "verify_action", R.after_verify, ["evaluate_progress", "recover_from_error", "finish_task"]
    )
    g.add_conditional_edges(
        "evaluate_progress", R.after_evaluate, ["check_cancellation", "recover_from_error", "finish_task"]
    )
    g.add_conditional_edges("recover_from_error", R.after_recover, ["check_cancellation", "finish_task"])
    g.add_edge("finish_task", END)
    return g.compile()


class DesktopAgent:
    """Runs one task at a time against a :class:`DesktopRuntime`."""

    def __init__(
        self,
        runtime: DesktopRuntime,
        planner: Planner,
        settings: Settings,
        repo: TaskRepository | None = None,
        emit: EventSink | None = None,
    ) -> None:
        self.runtime = runtime
        self.settings = settings
        self.repo = repo
        self.nodes = AgentNodes(runtime, planner, settings, repo, emit)
        self.graph = build_graph(self.nodes)

    def run(self, instruction: str) -> dict[str, Any]:
        """Execute the task and return the final state. Never raises for task-level failures."""
        task_id = self.repo.create_task(instruction) if self.repo else uuid.uuid4().hex[:12]
        state = new_state(task_id, instruction, time.time())
        try:
            final = self.graph.invoke(state, config={"recursion_limit": self.settings.recursion_limit})
        except TaskCancelled as exc:  # raised outside a guarded node (should not happen)
            final = {**state, "status": TaskStatus.CANCELLED.value, "final_result": f"Task stopped: {exc}"}
            self.nodes.finish_task(final)  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001 - e.g. GraphRecursionError
            log.exception("graph aborted")
            final = {
                **state,
                "status": TaskStatus.FAILED.value,
                "final_result": f"Internal error: {type(exc).__name__}",
            }
            self.nodes.finish_task(final)  # type: ignore[arg-type]
        finally:
            self.runtime.token.release_all()
        return dict(final)
