"""LangGraph nodes. Each node does one job and returns a partial state update."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from typing import Any

from ..config import Settings
from ..execution.cancellation import TaskCancelled, UserIntervention
from ..execution.executor import ResolvedAction
from ..llm.base import LLMAuthError, LLMDeploymentNotFound, LLMError, LLMNotConfigured
from ..llm.schemas import SCREEN_DEPENDENT, ActionBase, parse_action
from ..perception.grounding import GroundingError
from ..runtime import DesktopRuntime
from ..safety.approvals import ApprovalDecision
from ..safety.validator import ActionRejected
from ..storage.task_repository import TaskRepository
from ..utils.logging import get_logger, redact
from .planner import Planner
from .recovery import RepeatDetector, action_signature, decide_recovery
from .state import ActionRecord, AgentPhase, AgentState, ErrorInfo, TaskStatus
from .verification import ActionVerifier, VerifyContext

log = get_logger("nodes")

EventSink = Callable[[dict[str, Any]], None]
MAX_APPROVAL_ATTEMPTS = 3
MAX_USER_QUESTIONS = 2


class AgentNodes:
    def __init__(
        self,
        runtime: DesktopRuntime,
        planner: Planner,
        settings: Settings,
        repo: TaskRepository | None = None,
        emit: EventSink | None = None,
    ) -> None:
        self.rt = runtime
        self.planner = planner
        self.settings = settings
        self.repo = repo
        self._emit = emit or (lambda event: None)
        self.verifier = ActionVerifier(planner)
        self.detector = RepeatDetector(settings.max_repeated_actions)
        self._resolved: ResolvedAction | None = None
        self._decision: ApprovalDecision | None = None
        self._approval_attempts = 0
        self._asks = 0
        self._last_exec_ms = 0
        self._step_started = 0.0

    # ------------------------------------------------------------------ plumbing
    def emit(self, kind: str, **data: Any) -> None:
        try:
            self._emit({"type": kind, "time": time.time(), **data})
        except Exception:  # noqa: BLE001 - UI problems must never break the agent
            log.exception("event sink failed")

    def phase(self, phase: AgentPhase, operation: str = "") -> None:
        self.emit("phase", phase=phase.value, operation=operation)
        if operation:
            self.rt.overlay.set_operation(operation)

    def timeline(self, text: str, outcome: str = "") -> None:
        self.emit("timeline", text=text, outcome=outcome)

    def guard(self, fn: Callable[[AgentState], dict]) -> Callable[[AgentState], dict]:
        """Convert cancellations, user intervention and unexpected exceptions into state updates."""

        @functools.wraps(fn)
        def wrapper(state: AgentState) -> dict:
            try:
                return fn(state)
            except TaskCancelled as exc:
                return self._cancelled(str(exc))
            except UserIntervention as exc:
                self.rt.token.pause("user intervention")
                self.phase(AgentPhase.PAUSED, "Paused: you moved the mouse. Press Resume to continue.")
                self.timeline("Paused - manual mouse movement detected", "paused")
                return {
                    "error": ErrorInfo(kind="intervention", message=str(exc)).model_dump(),
                    "pause_status": True,
                }
            except ActionRejected as exc:
                kind = (
                    "stale"
                    if exc.kind == "stale_observation"
                    else ("blocked" if exc.kind == "blocked" else "validation")
                )
                return {"error": ErrorInfo(kind=kind, message=str(exc)).model_dump()}
            except GroundingError as exc:
                return {"error": ErrorInfo(kind="grounding", message=str(exc)).model_dump()}
            except (LLMAuthError, LLMDeploymentNotFound, LLMNotConfigured) as exc:
                provider_label = "Ollama" if self.settings.llm_mode == "offline" else "Azure OpenAI"
                return self._fatal(f"{provider_label} is not usable: {redact(exc)}")
            except LLMError as exc:
                return {"error": ErrorInfo(kind="llm", message=redact(exc)[:300]).model_dump()}
            except Exception as exc:  # noqa: BLE001
                log.exception("node %s crashed", fn.__name__)
                return {
                    "error": ErrorInfo(
                        kind="execution", message=f"{type(exc).__name__}: {redact(exc)}"[:300]
                    ).model_dump()
                }

        return wrapper

    def _cancelled(self, reason: str) -> dict:
        return {
            "status": TaskStatus.CANCELLED.value,
            "cancel_status": True,
            "error": None,
            "final_result": f"Task stopped: {reason or 'cancelled'}",
        }

    def _fatal(self, message: str) -> dict:
        return {"status": TaskStatus.FAILED.value, "error": None, "final_result": message}

    # ------------------------------------------------------------------ 1. initialize
    def initialize_task(self, state: AgentState) -> dict:
        self.rt.last_target = None
        self.rt.zoom_region = None
        self.rt.store.clear()
        self.rt.metrics.reset()
        self.detector.reset()
        self._resolved = self._decision = None
        self._asks = 0
        self.phase(AgentPhase.PLANNING, "Understanding the task")
        self.timeline(f"Task started: {state['instruction'][:120]}")
        plan = self.planner.make_plan(state["instruction"], self.rt.token)
        self.emit("plan", plan=plan, completed=[])
        return {
            "plan": plan,
            "started_at": time.time(),
            "llm_calls": state.get("llm_calls", 0) + 1,
            "status": TaskStatus.RUNNING.value,
        }

    # ------------------------------------------------------------------ 2. cancellation / limits
    def check_cancellation(self, state: AgentState) -> dict:
        token = self.rt.token
        if token.is_paused:
            self.phase(AgentPhase.PAUSED, "Paused")
            self.emit("status", status=TaskStatus.PAUSED.value)
        token.checkpoint()  # blocks while paused; raises TaskCancelled after a stop
        if state.get("pause_status"):
            self.phase(AgentPhase.OBSERVING, "Resumed")
        if time.time() - state["started_at"] > self.settings.max_task_duration_seconds:
            return self._fatal(
                f"Stopped: exceeded the {self.settings.max_task_duration_seconds}s time limit."
            )
        if state["step"] >= self.settings.max_agent_steps:
            return self._fatal(
                f"Stopped: reached the maximum of {self.settings.max_agent_steps} steps without finishing."
            )
        if state.get("llm_calls", 0) >= self.settings.max_llm_calls:
            return self._fatal("Stopped: reached the maximum number of model calls.")
        return {"pause_status": False, "cancel_status": False}

    # ------------------------------------------------------------------ 3. observe
    def _observe(self) -> dict:
        region, self.rt.zoom_region = self.rt.zoom_region, None
        try:
            obs = self.rt.observe(region)
        except ValueError:
            obs = self.rt.observe()
        window = obs.active_window
        if self.rt.settings.save_screenshots:  # opt-in debugging aid; images are otherwise memory-only
            try:
                folder = self.rt.settings.data_path / "screenshots"
                folder.mkdir(parents=True, exist_ok=True)
                obs.image.save(folder / f"{obs.observation_id}.png")
            except OSError:
                log.warning("Could not save debug screenshot")
        self.emit("screenshot", image=obs.image.copy(), region=obs.region, observation_id=obs.observation_id)
        return {
            "observation_id": obs.observation_id,
            "screen_width": obs.screen.width,
            "screen_height": obs.screen.height,
            "active_app": window.process_name if window else "",
            "active_window_title": window.title if window else "",
        }

    def observe_screen(self, state: AgentState) -> dict:
        if state.get("observation_fresh") and self.rt.store.get(state.get("observation_id")):
            return {"observation_fresh": False}  # observe_result just captured this screen
        self.phase(AgentPhase.OBSERVING, "Looking at the screen")
        update = self._observe()
        update["observation_fresh"] = False
        return update

    # ------------------------------------------------------------------ 4. UI elements
    def _discover(self, observation_id: str) -> dict:
        obs = self.rt.store.get(observation_id)
        if obs is None:
            return {}
        elements = self.rt.discover_elements(obs)
        return {
            "ui_elements": [e.model_dump(mode="json") for e in elements[:150]],
            "elements_for": observation_id,
            "visual_summary": "",
        }

    def discover_ui_elements(self, state: AgentState) -> dict:
        oid = state["observation_id"]
        if state.get("elements_for") == oid:
            return {}
        return self._discover(oid)

    # ------------------------------------------------------------------ 5. plan
    def plan_next_action(self, state: AgentState) -> dict:
        self.phase(AgentPhase.PLANNING, "Deciding the next action")
        obs = self.rt.store.get(state["observation_id"])
        if obs is None:
            return {"error": ErrorInfo(kind="stale", message="observation expired").model_dump()}
        started = time.perf_counter()
        calls = state.get("llm_calls", 0) + 1
        try:
            action = self.planner.decide(state, obs, obs.elements, self.rt.token)
        finally:
            self.rt.metrics.record("llm", (time.perf_counter() - started) * 1000)
        update: dict[str, Any] = {
            "pending_action": action.model_dump(mode="json", by_alias=True),
            "pending_summary": action.describe(),
            "llm_calls": calls,
            "feedback": [],
            "error": None,
            "approval_status": "none",
            "needs_approval": False,
        }
        if action.current_objective:
            update["current_objective"] = action.current_objective
        return update

    # ------------------------------------------------------------------ 6. ground
    def _action(self, state: AgentState) -> ActionBase:
        return parse_action(state["pending_action"])

    def ground_action(self, state: AgentState) -> dict:
        action = self._action(state)
        obs = self.rt.store.get(state["observation_id"])
        if isinstance(action, SCREEN_DEPENDENT):
            self.phase(AgentPhase.GROUNDING, f"Locating target for: {action.describe()}")
        self._resolved = self.rt.ground(action, obs, obs.elements if obs else [])
        return {}

    # ------------------------------------------------------------------ 7. validate + policy
    def validate_action(self, state: AgentState) -> dict:
        action = self._action(state)
        assert self._resolved is not None
        elements = (
            self.rt.store.get(state["observation_id"]).elements
            if self.rt.store.get(state["observation_id"])
            else []
        )
        self.rt.validate(action, elements)
        assessment, _ctx = self.rt.assess(self._resolved, elements)
        update: dict[str, Any] = {
            "risk_level": assessment.level.name,
            "risk_reasons": assessment.reasons,
            "needs_approval": assessment.requires_approval,
        }
        if assessment.blocked:
            kind = "manual_entry" if assessment.manual_entry_required else "blocked"
            update["error"] = ErrorInfo(kind=kind, message="; ".join(assessment.reasons)).model_dump()
            self.timeline(
                f"Blocked by safety policy: {assessment.reasons[0] if assessment.reasons else ''}", "blocked"
            )
        self._approval_attempts = 0
        return update

    # ------------------------------------------------------------------ 8. approval
    def request_approval(self, state: AgentState) -> dict:
        assert self._resolved is not None
        self._approval_attempts += 1
        if self._approval_attempts > MAX_APPROVAL_ATTEMPTS:
            return {
                "error": ErrorInfo(
                    kind="execution", message="the target kept changing while waiting for approval"
                ).model_dump()
            }
        obs = self.rt.store.get(state["observation_id"])
        assessment, ctx = self.rt.assess(self._resolved, obs.elements if obs else [])
        request = self.rt.approval_request(self._resolved, assessment, ctx)
        self.phase(AgentPhase.WAITING_APPROVAL, f"Waiting for your approval: {request.description}")
        self.emit("status", status=TaskStatus.WAITING_APPROVAL.value)
        self.timeline(f"Approval requested: {request.description}", "waiting")
        decision = self.rt.request_approval(request)
        self._decision = decision
        if not decision.granted:
            self.timeline(f"You denied: {request.description}", "denied")
            return {
                "approval_status": "denied",
                "error": ErrorInfo(kind="denied", message="the user denied this action").model_dump(),
                "approval_binding": request.binding,
            }
        self.emit("status", status=TaskStatus.RUNNING.value)
        return {"approval_status": "approved", "approval_binding": request.binding}

    # ------------------------------------------------------------------ 9. preview
    def preview_action(self, state: AgentState) -> dict:
        assert self._resolved is not None
        action = self._resolved.action
        if self._resolved.target is not None:
            self.phase(AgentPhase.MOVING, action.describe())
        else:
            self.phase(AgentPhase.EXECUTING, action.describe())
        self.rt.preview(self._resolved)
        self.rt.recheck(self._resolved)
        if state.get("approval_status") == "approved" and self._decision is not None:
            if not self.rt.approvals.still_valid(self._decision, self.rt.binding(self._resolved)):
                self.timeline("Target changed after approval - asking again", "invalidated")
                return {"approval_status": "invalidated"}
        return {}

    # ------------------------------------------------------------------ 10. execute
    def execute_action(self, state: AgentState) -> dict:
        assert self._resolved is not None
        action = self._resolved.action
        self.phase(AgentPhase.EXECUTING, action.describe())
        result = self.rt.execute(self._resolved)
        self._last_exec_ms = result.duration_ms
        step = state["step"] + 1
        update: dict[str, Any] = {
            "step": step,
            "pre_action_observation_id": state["observation_id"],
            "last_result": {
                "ok": result.ok,
                "message": result.message,
                "data": {k: v for k, v in result.data.items() if k != "zoom_region"},
            },
        }
        self.emit("step", step=step)
        if not result.ok:
            update["error"] = ErrorInfo(kind="execution", message=result.message).model_dump()
            self.timeline(f"{action.describe()}", f"failed: {result.message[:80]}")
        return update

    # ------------------------------------------------------------------ 11. observe result
    def observe_result(self, state: AgentState) -> dict:
        self.rt.token.sleep(self.settings.post_action_delay)  # let the UI settle
        self.phase(AgentPhase.OBSERVING, "Checking the result")
        update = self._observe()
        update.update(self._discover(update["observation_id"]))
        update["observation_fresh"] = True
        return update

    # ------------------------------------------------------------------ 12. verify
    def verify_action(self, state: AgentState) -> dict:
        action = self._action(state)
        step = state["step"]
        name = str(getattr(action, "action", ""))

        if name == "fail":
            return {
                "status": TaskStatus.FAILED.value,
                "final_result": getattr(action, "reason", "The agent reported failure."),
                "error": None,
            }
        if name == "complete":
            return self._verify_completion(state, action)

        self.phase(AgentPhase.VERIFYING, "Verifying the result")
        before = self.rt.store.get(state.get("pre_action_observation_id"))
        after = self.rt.store.get(state["observation_id"])
        target_rect = self._resolved.target.rect if self._resolved and self._resolved.target else None
        last = state.get("last_result") or {}
        t0 = time.perf_counter()
        verification = self.verifier.verify(
            VerifyContext(
                action,
                bool(last.get("ok", True)),
                last.get("message", ""),
                before,
                after,
                state.get("risk_level", "LOW"),
                target_rect,
                self.rt.token,
            )
        )
        self.rt.metrics.record("verification", (time.perf_counter() - t0) * 1000)

        target_label = self._resolved.target.label if self._resolved and self._resolved.target else ""
        text = getattr(action, "text", "") or getattr(action, "key", "") or ""
        record = ActionRecord(
            step=step,
            action=name,
            description=action.describe(),
            target=target_label,
            execution_ok=bool(last.get("ok", True)),
            execution_message=last.get("message", "")[:160],
            verification=verification.status,
            verification_detail=verification.detail[:160],
            state_hash=after.image_hash if after else 0,
            duration_ms=self._last_exec_ms,
            signature=action_signature(name, target_label or str(getattr(action, "element_id", "")), text),
        )
        history = (state.get("previous_actions") or []) + [record.model_dump()]
        update: dict[str, Any] = {
            "previous_actions": history[-30:],
            "last_verification": verification.model_dump(),
        }
        completed = list(state.get("completed_subtasks") or [])
        if verification.status == "verified" and action.completed_subtask:
            completed.append(action.completed_subtask)
            update["completed_subtasks"] = completed
            self.emit("plan", plan=state.get("plan", []), completed=completed)
        outcome = {
            "verified": "verified",
            "failed": "FAILED",
            "inconclusive": "unconfirmed",
            "not_applicable": "done",
        }[verification.status]
        self.timeline(
            f"{last.get('message') or action.describe()}",
            f"{outcome}" + (f" ({verification.detail[:60]})" if verification.detail else ""),
        )
        if self.repo and state.get("task_id"):
            self.repo.add_action(
                state["task_id"],
                step,
                name,
                action.describe(),
                "ok" if record.execution_ok else "failed",
                verification.status,
                record.duration_ms,
            )
        if verification.status == "failed":
            update["error"] = ErrorInfo(
                kind="verification", message=verification.detail or "expected result not observed"
            ).model_dump()
        return update

    def _verify_completion(self, state: AgentState, action: ActionBase) -> dict:
        claimed = getattr(action, "summary_text", "") or action.describe()
        if self.settings.verify_completion and state.get("completion_rejections", 0) < 2:
            self.phase(AgentPhase.VERIFYING, "Checking the task is really complete")
            obs = self.rt.store.get(state["observation_id"])
            if obs is not None:
                try:
                    complete, reason = self.planner.check_completion(
                        state["instruction"], claimed, obs, obs.elements, self.rt.token
                    )
                except LLMError as exc:
                    log.warning("completion check unavailable (%s); accepting the claim as unverified", exc)
                    complete, reason = True, "completion could not be independently verified"
                if not complete:
                    self.timeline("Completion claim rejected", reason[:100])
                    return {
                        "completion_rejections": state.get("completion_rejections", 0) + 1,
                        "feedback": [
                            f"You called complete but the screen does not show it: {reason}. Continue the task."
                        ],
                        "pending_action": None,
                        "llm_calls": state.get("llm_calls", 0) + 1,
                    }
        self.timeline("Task complete", claimed[:100])
        return {
            "status": TaskStatus.COMPLETED.value,
            "final_result": claimed or "Task completed.",
            "error": None,
        }

    # ------------------------------------------------------------------ 13. evaluate
    def evaluate_progress(self, state: AgentState) -> dict:
        history = state.get("previous_actions") or []
        executed = state.get("pending_action") is not None  # False after a rejected completion claim
        if executed and history and self.detector.record(ActionRecord(**history[-1])):
            last = history[-1]
            return {
                "error": ErrorInfo(
                    kind="repeated",
                    message=f"'{last['description']}' repeated {self.settings.max_repeated_actions} times with the screen unchanged",
                ).model_dump()
            }
        verification = state.get("last_verification") or {}
        if verification.get("status") == "inconclusive" and verification.get("method") == "no_change":
            # No progress: keep the retry counter so repeated futile actions eventually stop the task.
            return {
                "retry_count": state.get("retry_count", 0) + (1 if executed else 0),
                "feedback": [
                    "Your last action produced no observable change. Verify it had the intended effect before continuing."
                ],
            }
        return {"retry_count": 0, "error": None}

    # ------------------------------------------------------------------ 14. recover
    def recover_from_error(self, state: AgentState) -> dict:
        error = ErrorInfo(**state["error"])
        retry = state.get("retry_count", 0)
        can_ask = self.rt.executor.user_input is not None
        decision = decide_recovery(error, retry, self.settings.max_action_retries, can_ask)
        log.info("recovery: %s -> %s (retry %d)", error.kind, decision.kind, retry)
        self.timeline(f"Problem: {error.message[:100]}", decision.kind)
        update: dict[str, Any] = {
            "error": None,
            "pending_action": None,
            "observation_fresh": False,
            "retry_count": retry + 1,
        }
        feedback = list(state.get("feedback") or [])
        if decision.feedback:
            feedback.append(decision.feedback)
        update["feedback"] = feedback

        if decision.kind == "fail":
            update.update(self._fatal(decision.message or error.message))
        elif decision.kind == "pause":
            update["retry_count"] = retry
            self.rt.token.checkpoint()  # blocks until the user resumes (or stops)
            self.phase(AgentPhase.OBSERVING, "Resumed - re-checking the screen")
        elif (
            decision.kind == "ask_user" and self._asks >= MAX_USER_QUESTIONS and error.kind != "manual_entry"
        ):
            update.update(self._fatal(f"Stopped after {self._asks} attempts to get help: {error.message}"))
        elif decision.kind == "ask_user":
            self._asks += 1
            self.phase(AgentPhase.WAITING_APPROVAL, decision.message)
            answer = (
                self.rt.executor.user_input(decision.message, error.kind == "manual_entry")
                if can_ask
                else None
            )
            if answer is None:
                update.update(self._fatal(f"Stopped: {error.message}"))
            else:
                # one more failure after the user's help re-asks (bounded by MAX_USER_QUESTIONS)
                update["retry_count"] = (
                    0 if error.kind == "manual_entry" else max(0, self.settings.max_action_retries - 1)
                )
                note = (
                    "The user handled the sensitive entry manually."
                    if error.kind == "manual_entry"
                    else f"The user says: {answer}"
                )
                update["feedback"] = feedback + [note]
        if decision.wait_seconds:
            self.rt.token.sleep(decision.wait_seconds)
        return update

    # ------------------------------------------------------------------ 15. finish
    def finish_task(self, state: AgentState) -> dict:
        status = state.get("status") or TaskStatus.FAILED.value
        if status == TaskStatus.RUNNING.value:
            status = TaskStatus.FAILED.value
        summary = state.get("final_result", "")
        self.rt.token.release_all()
        self.rt.overlay.clear_target()
        phase = {TaskStatus.COMPLETED.value: AgentPhase.COMPLETED}.get(status, AgentPhase.FAILED)
        if status == TaskStatus.CANCELLED.value:
            phase = AgentPhase.IDLE
        self.phase(phase, summary[:140])
        self.timeline(f"Finished ({status})", summary[:120])
        if self.repo and state.get("task_id"):
            self.repo.finish_task(
                state["task_id"],
                status,
                state.get("step", 0),
                summary if status == "completed" else "",
                "" if status == "completed" else summary,
            )
        log.info("task %s finished: %s | latency %s", state.get("task_id"), status, self.rt.metrics.summary())
        self.emit(
            "finished",
            status=status,
            summary=summary,
            steps=state.get("step", 0),
            metrics=self.rt.metrics.summary(),
        )
        return {"status": status}
