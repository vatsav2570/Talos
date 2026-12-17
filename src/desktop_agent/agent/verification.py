"""Post-action verification.

Deterministic evidence is preferred (window/process change, new or vanished elements, expected
text appearing, region pixel change). A model call is used only when the action had a consequential
risk level and the deterministic checks were inconclusive. A screen that did not change is
reported as ``inconclusive`` (not failure): some actions legitimately change only internal state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..llm.base import LLMError
from ..llm.schemas import (
    ActionBase,
    KeyboardShortcutAction,
    PressKeyAction,
    ScrollAction,
    TypeTextAction,
    WaitAction,
    WindowAction,
    ZoomAction,
)
from ..models import UIElement
from ..perception.image_utils import hamming, region_diff_ratio
from ..perception.screenshot import Observation
from ..utils.logging import get_logger
from .planner import Planner
from .state import VerificationResult

log = get_logger("verify")

_STOP = {
    "that",
    "this",
    "with",
    "from",
    "into",
    "should",
    "will",
    "then",
    "when",
    "appears",
    "appear",
    "shows",
    "show",
    "visible",
    "opens",
    "open",
    "window",
    "page",
    "text",
    "field",
    "button",
    "click",
    "clicked",
    "the",
    "and",
    "for",
    "are",
    "has",
    "have",
    "been",
    "becomes",
    "displayed",
    "display",
    "result",
}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", text.lower()) if w not in _STOP}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _names(elements: list[UIElement]) -> set[str]:
    return {_norm(e.name) for e in elements if e.name}


def screen_signature(obs: Observation | None) -> int:
    return obs.image_hash if obs else 0


@dataclass
class VerifyContext:
    action: ActionBase
    exec_ok: bool
    exec_message: str
    before: Observation | None
    after: Observation | None
    risk_level: str = "LOW"
    target_rect: Any = None  # Rect | None - where the action took place
    cancel: Any = None


class ActionVerifier:
    def __init__(self, planner: Planner | None = None, hash_threshold: int = 2) -> None:
        self.planner = planner
        self.hash_threshold = hash_threshold

    def verify(self, ctx: VerifyContext) -> VerificationResult:
        action = ctx.action
        if not ctx.exec_ok:
            return VerificationResult(status="failed", method="tool_result", detail=ctx.exec_message[:200])
        if isinstance(action, WaitAction | ZoomAction):
            return VerificationResult(status="not_applicable", method="none")
        if ctx.after is None:
            return VerificationResult(
                status="inconclusive", method="none", detail="no observation after the action"
            )

        before_elems = ctx.before.elements if ctx.before else []
        after_elems = ctx.after.elements
        changes = self._changes(ctx, before_elems, after_elems)

        # 1. explicit tool result + typed text visible
        if isinstance(action, TypeTextAction):
            needle = _norm(action.text)[:60]
            haystack = " ".join(_norm(e.value or "") + " " + _norm(e.name) for e in after_elems)
            title = _norm(ctx.after.active_window.title) if ctx.after.active_window else ""
            if needle and (needle in haystack or needle in title):
                return VerificationResult(
                    status="verified", method="uia_text", detail="typed text is visible in a control"
                )
            if changes["region_changed"]:
                return VerificationResult(
                    status="inconclusive",
                    method="region_diff",
                    detail="screen changed near the target; typed text not exposed by UI Automation",
                )
            return VerificationResult(
                status="inconclusive", method="none", detail="typed text not found and no visible change"
            )

        if isinstance(action, WindowAction):
            if action.action in ("switch_window", "focus_window"):
                title = (ctx.after.active_window.title if ctx.after.active_window else "").lower()
                proc = (ctx.after.active_window.process_name if ctx.after.active_window else "").lower()
                wanted_ok = (action.title_contains.lower() in title if action.title_contains else True) and (
                    action.process_name.lower() in proc if action.process_name else True
                )
                return VerificationResult(
                    status="verified" if wanted_ok else "failed",
                    method="active_window",
                    detail=f"foreground is '{title}'",
                )

        # 2. expected result text appearing (only *new* evidence counts)
        expected = _tokens(action.expected_result)
        if expected:
            new_names = " ".join(_names(after_elems) - _names(before_elems))
            title_after = _norm(ctx.after.active_window.title) if ctx.after.active_window else ""
            value_text = " ".join(_norm(e.value or "") for e in after_elems)
            evidence = f"{new_names} {title_after} {value_text}"
            hits = {t for t in expected if t in evidence}
            if hits and len(hits) >= max(1, len(expected) // 3):
                return VerificationResult(
                    status="verified", method="expected_text", detail=f"found: {', '.join(sorted(hits)[:4])}"
                )

        # 3. window identity changes are strong evidence for navigation-like actions
        if (
            changes["window_changed"]
            and isinstance(action, PressKeyAction | KeyboardShortcutAction)
            or (changes["window_changed"] and changes["new_elements"])
        ):
            return VerificationResult(
                status="verified" if expected else "inconclusive",
                method="active_window",
                detail="the active window changed"
                + ("" if expected else " (no expected result to compare against)"),
            )

        if isinstance(action, ScrollAction):
            return (
                VerificationResult(status="verified", method="region_diff", detail="content moved")
                if changes["screen_changed"]
                else VerificationResult(
                    status="inconclusive", method="region_diff", detail="content did not move (end of page?)"
                )
            )

        # 4. consequential action + nothing conclusive -> ask the model, if available
        semantic = self._semantic(ctx)
        if semantic is not None:
            return semantic

        if changes["screen_changed"] or changes["new_elements"] or changes["gone_elements"]:
            return VerificationResult(
                status="inconclusive",
                method="ui_changed",
                detail="the UI changed, but the expected result was not confirmed",
            )
        return VerificationResult(status="inconclusive", method="no_change", detail="no observable change")

    # --- helpers ------------------------------------------------------------------------------
    def _changes(
        self, ctx: VerifyContext, before_elems: list[UIElement], after_elems: list[UIElement]
    ) -> dict[str, bool]:
        before, after = ctx.before, ctx.after
        window_changed = bool(
            before
            and after
            and before.active_window
            and after.active_window
            and (
                before.active_window.hwnd != after.active_window.hwnd
                or before.active_window.title != after.active_window.title
            )
        )
        screen_changed = bool(
            before and after and hamming(before.image_hash, after.image_hash) > self.hash_threshold
        )
        region_changed = screen_changed
        if before and after and ctx.target_rect is not None and before.region == after.region:
            region_changed = (
                region_diff_ratio(
                    before.image,
                    after.image,
                    ctx.target_rect.inflate(120),
                    (before.region.left, before.region.top),
                )
                > 0.002
            )
        b, a = _names(before_elems), _names(after_elems)
        return {
            "window_changed": window_changed,
            "screen_changed": screen_changed,
            "region_changed": region_changed,
            "new_elements": len(a - b) > 0,
            "gone_elements": len(b - a) > 0,
        }

    def _semantic(self, ctx: VerifyContext) -> VerificationResult | None:
        if (
            self.planner is None
            or ctx.risk_level not in {"MODERATE", "HIGH"}
            or not ctx.action.expected_result
            or ctx.after is None
        ):
            return None
        try:
            before_desc = (
                ctx.before.active_window.short() if ctx.before and ctx.before.active_window else "unknown"
            )
            verdict, reason = self.planner.check_action(
                ctx.action.describe(),
                ctx.action.expected_result,
                before_desc,
                ctx.after,
                ctx.after.elements,
                ctx.cancel,
            )
        except LLMError as exc:
            log.warning("semantic verification unavailable: %s", exc)
            return None
        status = {"yes": "verified", "no": "failed", "unclear": "inconclusive"}[verdict]
        return VerificationResult(status=status, method="llm_semantic", detail=reason)


def is_no_change(result: VerificationResult) -> bool:
    return result.method == "no_change"
