"""DesktopRuntime: composition root for everything that observes or acts on the desktop.

Both the LangGraph agent and the tool registry (and therefore the MCP server) go through the
same staged pipeline here, so no caller can bypass validation, policy or approval:

    observe -> discover -> ground -> validate -> assess -> approve -> preview -> recheck -> execute
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field

from .backend import DesktopBackend
from .config import Settings
from .execution.cancellation import CancellationToken
from .execution.executor import (
    DesktopActionExecutor,
    ExecutionResult,
    NullOverlay,
    OverlayPort,
    ResolvedAction,
    UserInputHandler,
)
from .execution.keyboard import KeyboardController
from .execution.mouse import MouseController
from .llm.base import LLMProvider
from .llm.schemas import (
    ActionBase,
    ClickElementAction,
    DragDropAction,
    PointerBase,
    ScrollAction,
    TypeTextAction,
    ZoomAction,
)
from .models import Rect, UIElement
from .perception.grounding import GroundedTarget, GroundingEngine, GroundingError, VisionGrounder
from .perception.omniparser import OmniParserProvider, merge_with_uia
from .perception.screenshot import Observation, ObservationStore, ScreenObservationService
from .safety.approvals import ApprovalDecision, ApprovalManager, ApprovalRequest, compute_binding
from .safety.policy import ActionContext, PolicyEngine, RiskAssessment, mask_text
from .safety.validator import ActionRejected, ActionValidator, ValidationContext
from .utils.logging import get_logger

log = get_logger("runtime")


class Metrics:
    """Per-stage latency tracking (screenshot, UIA, LLM, grounding, cursor, execution, verification)."""

    def __init__(self) -> None:
        self.samples: dict[str, list[float]] = defaultdict(list)

    def record(self, stage: str, ms: float) -> None:
        self.samples[stage].append(ms)
        log.debug("latency %-12s %7.1f ms", stage, ms)

    def summary(self) -> dict[str, dict[str, float]]:
        return {
            k: {
                "count": len(v),
                "total_ms": round(sum(v), 1),
                "avg_ms": round(sum(v) / len(v), 1),
                "max_ms": round(max(v), 1),
            }
            for k, v in self.samples.items()
        }

    def reset(self) -> None:
        self.samples.clear()


@dataclass
class PipelineResult:
    ok: bool
    message: str
    stage: str = ""  # stage that stopped the action, if any
    execution: ExecutionResult | None = None
    assessment: RiskAssessment | None = None
    data: dict = field(default_factory=dict)


class DesktopRuntime:
    def __init__(
        self,
        settings: Settings,
        backend: DesktopBackend,
        token: CancellationToken | None = None,
        overlay: OverlayPort | None = None,
        approval_handler=None,
        user_input_handler: UserInputHandler | None = None,
        vision_provider: LLMProvider | None = None,
    ) -> None:
        self.settings = settings
        self.backend = backend
        self.token = token or CancellationToken()
        self.overlay: OverlayPort = overlay or NullOverlay()
        self.metrics = Metrics()
        self.store = ObservationStore()
        self.observer = ScreenObservationService(
            backend.capturer, backend.windows, backend.cursor_provider, self.store, self.overlay.capture_guard
        )
        vision = (
            VisionGrounder(vision_provider, settings.screenshot_max_side, settings.use_set_of_mark)
            if vision_provider
            else None
        )
        self.grounding = GroundingEngine(settings.grounding_mode, vision, settings.screenshot_max_side)
        self.validator = ActionValidator()
        self.policy = PolicyEngine(settings.enable_confirmations)
        self.approvals = ApprovalManager(approval_handler)
        self.mouse = MouseController(backend.input, self.token, settings.cursor_movement_duration)
        self.keyboard = KeyboardController(backend.input, backend.clipboard, self.token)
        self.executor = DesktopActionExecutor(
            self.mouse,
            self.keyboard,
            backend.windows,
            self.token,
            self.overlay,
            settings.action_preview_delay,
            user_input_handler,
        )
        self.omniparser = (
            OmniParserProvider(settings.omniparser_path)
            if settings.enable_omniparser and settings.omniparser_path
            else None
        )
        self.last_target: UIElement | None = None
        self.zoom_region: Rect | None = None

    # --- observation --------------------------------------------------------------
    def observe(self, region: Rect | None = None) -> Observation:
        t = time.perf_counter()
        obs = self.observer.capture(region) if region else self.observer.capture_screen()
        self.metrics.record("screenshot", (time.perf_counter() - t) * 1000)
        return obs

    def discover_elements(self, obs: Observation) -> list[UIElement]:
        """UI Automation (+ optional OmniParser) elements for the observed window."""
        elements: list[UIElement] = []
        mode = self.settings.grounding_mode
        if mode != "vision_only":
            t = time.perf_counter()
            hwnd = obs.active_window.hwnd if obs.active_window else None
            try:
                elements = self.backend.uia.get_elements(
                    hwnd, include_taskbar=not self.settings.restrict_to_active_window
                )
            except Exception:  # noqa: BLE001 - UIA can fail on exotic windows; degrade to vision
                log.warning("UI Automation inspection failed", exc_info=True)
            # keep only controls that intersect the observed region
            elements = [e for e in elements if e.bounds.intersects(obs.region)]
            for i, e in enumerate(elements, start=1):
                e.element_id = i
            self.metrics.record("uia", (time.perf_counter() - t) * 1000)
        if self.omniparser is not None and mode != "uia_only":
            try:
                detected = self.omniparser.detect(obs.image, obs.region)
                elements = merge_with_uia(elements, detected)
            except Exception:  # noqa: BLE001
                log.warning("OmniParser failed; continuing without it", exc_info=True)
        obs.elements = elements
        return elements

    # --- stage: grounding ---------------------------------------------------------------
    def ground(
        self, action: ActionBase, obs: Observation | None, elements: list[UIElement]
    ) -> ResolvedAction:
        t = time.perf_counter()
        resolved = ResolvedAction(action=action, observation_id=obs.observation_id if obs else None)
        if obs is None:
            return resolved
        g = self.grounding
        try:
            if isinstance(action, ClickElementAction):
                resolved.target = g.from_element(elements, action.element_id, obs.screen)
            elif isinstance(action, PointerBase):
                if action.x is not None and action.y is not None:
                    resolved.target = g.from_point(obs, elements, action.coordinate_space, action.x, action.y)
                else:
                    resolved.target = g.from_description(
                        obs, elements, action.target_description or "", self.token
                    )
            elif isinstance(action, DragDropAction):
                resolved.target = (
                    g.from_element(elements, action.from_element_id, obs.screen)
                    if action.from_element_id is not None
                    else g.from_point(obs, elements, action.coordinate_space, action.from_x, action.from_y)
                )
                resolved.end_target = (
                    g.from_element(elements, action.to_element_id, obs.screen)
                    if action.to_element_id is not None
                    else g.from_point(obs, elements, action.coordinate_space, action.to_x, action.to_y)
                )
            elif isinstance(action, ScrollAction):
                if action.element_id is not None:
                    resolved.target = g.from_element(elements, action.element_id, obs.screen)
                elif action.x is not None and action.y is not None:
                    resolved.target = g.from_point(obs, elements, action.coordinate_space, action.x, action.y)
                else:  # scroll in the middle of the observed region (cursor must be over the content)
                    cx, cy = obs.region.center
                    resolved.target = GroundedTarget(cx, cy, None, "coordinates", 0.6, None, "content area")
            elif isinstance(action, ZoomAction):
                resolved.zoom_region = obs.mapper(self.settings.screenshot_max_side).rect_to_screen(
                    "normalized_1000", action.x1, action.y1, action.x2, action.y2
                )
        finally:
            self.metrics.record("grounding", (time.perf_counter() - t) * 1000)
        return resolved

    # --- stage: validation + policy ----------------------------------------------------
    def validate(self, action: ActionBase, elements: list[UIElement]) -> Observation | None:
        ctx = ValidationContext(
            self.store, self.observer.screen_rect(), self.backend.windows.active_window(), elements
        )
        return self.validator.validate(action, ctx)

    def assess(
        self, resolved: ResolvedAction, elements: list[UIElement]
    ) -> tuple[RiskAssessment, ActionContext]:
        ctx = ActionContext(
            window=self.backend.windows.active_window(),
            target=resolved.target.element if resolved.target else None,
            last_target=self.last_target,
            elements=elements,
        )
        return self.policy.assess(resolved.action, ctx), ctx

    # --- stage: approval ---------------------------------------------------------------
    def binding(self, resolved: ResolvedAction, window=None) -> str:
        t = resolved.target
        return compute_binding(
            resolved.action,
            t.element if t else None,
            (t.x, t.y) if t else None,
            window if window is not None else self.backend.windows.active_window(),
            resolved.observation_id,
        )

    def approval_request(
        self, resolved: ResolvedAction, assessment: RiskAssessment, ctx: ActionContext
    ) -> ApprovalRequest:
        action = resolved.action
        details: dict = {}
        if isinstance(action, TypeTextAction):
            details["text"] = mask_text(action.text)
        if getattr(action, "keys", None):
            details["keys"] = "+".join(action.keys)
        if getattr(action, "key", None):
            details["key"] = action.key
        if resolved.target:
            details["screen_position"] = f"({resolved.target.x}, {resolved.target.y})"
        window = ctx.window
        return ApprovalRequest(
            request_id=self.approvals.new_id(),
            action_name=str(getattr(action, "action", "")),
            description=action.describe(),
            target=(resolved.target.label if resolved.target else "") or "(no pointer target)",
            window=window.short() if window else "(unknown window)",
            risk=assessment.level.name,
            reasons=tuple(assessment.reasons),
            details=details,
            binding=self.binding(resolved, window),
        )

    def request_approval(self, request: ApprovalRequest) -> ApprovalDecision:
        return self.approvals.request(request)

    # --- stage: preview + execute -------------------------------------------------------
    def preview(self, resolved: ResolvedAction) -> None:
        t = time.perf_counter()
        try:
            self.executor.preview(resolved)
        finally:
            self.metrics.record("cursor", (time.perf_counter() - t) * 1000)

    def recheck(self, resolved: ResolvedAction) -> None:
        """Just before acting: the observation must still describe what is on screen."""
        obs = self.store.get(resolved.observation_id)
        if obs is None or resolved.target is None:
            return
        current = self.backend.windows.active_window()
        if obs.active_window and current and obs.active_window.hwnd != current.hwnd:
            raise ActionRejected(
                "stale_observation", f"active window changed to '{current.title}' while moving the cursor"
            )

    def execute(self, resolved: ResolvedAction) -> ExecutionResult:
        t = time.perf_counter()
        result = self.executor.execute(resolved)
        self.metrics.record("execution", (time.perf_counter() - t) * 1000)
        if result.ok and resolved.target is not None:
            self.last_target = resolved.target.element  # typing-destination hint for the policy engine
        if result.ok and isinstance(resolved.action, ZoomAction):
            self.zoom_region = resolved.zoom_region
        return result

    # --- full pipeline (tools / MCP) --------------------------------------------------------
    def run_action(self, action: ActionBase, observation_id: str | None = None) -> PipelineResult:
        """Run one action through every safety stage. Used by the tool registry and MCP."""
        obs = self.store.get(observation_id) if observation_id else self.store.latest()
        elements = obs.elements if obs else []
        try:
            obs = self.validate(action, elements)
            resolved = self.ground(action, obs, elements)
            assessment, ctx = self.assess(resolved, elements)
            if assessment.blocked:
                return PipelineResult(
                    False, "Blocked: " + "; ".join(assessment.reasons), "policy", assessment=assessment
                )
            if assessment.requires_approval:
                request = self.approval_request(resolved, assessment, ctx)
                decision = self.request_approval(request)
                if not decision.granted:
                    return PipelineResult(
                        False, "The user did not approve this action.", "approval", assessment=assessment
                    )
                self.preview(resolved)
                self.recheck(resolved)
                if not self.approvals.still_valid(decision, self.binding(resolved)):
                    return PipelineResult(
                        False,
                        "The target changed after approval; approval invalidated.",
                        "approval",
                        assessment=assessment,
                    )
            else:
                self.preview(resolved)
                self.recheck(resolved)
            result = self.execute(resolved)
            return PipelineResult(result.ok, result.message, "execute", result, assessment, result.data)
        except ActionRejected as exc:
            return PipelineResult(False, f"Rejected ({exc.kind}): {exc}", "validate")
        except GroundingError as exc:
            return PipelineResult(False, f"Could not locate target ({exc.kind}): {exc}", "ground")
