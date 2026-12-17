"""Independent risk classification.

The model's own confidence or self-reported risk is *never* consulted. Risk is computed from what
the application can observe: the target UI element, the active window, the typed text and the key
combination. Keywords found in the model's description can only *raise* risk, never lower it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import IntEnum

from ..llm.schemas import (
    ActionBase,
    ClickAction,
    ClickElementAction,
    DoubleClickAction,
    DragDropAction,
    KeyboardShortcutAction,
    PressKeyAction,
    RightClickAction,
    TypeTextAction,
    WindowAction,
)
from ..models import UIElement, WindowInfo
from .keys import normalize_key


class RiskLevel(IntEnum):
    LOW = 0
    MODERATE = 1  # reversible but notable: needs approval when confirmations are enabled
    HIGH = 2  # consequential: always needs approval
    BLOCKED = 3  # never performed by the agent


@dataclass
class ActionContext:
    window: WindowInfo | None = None
    target: UIElement | None = None
    last_target: UIElement | None = None  # element the previous action focused (typing destination hint)
    elements: list[UIElement] = field(default_factory=list)


@dataclass
class RiskAssessment:
    level: RiskLevel = RiskLevel.LOW
    reasons: list[str] = field(default_factory=list)
    manual_entry_required: bool = False  # user must type this themselves (secrets)
    requires_approval: bool = False

    @property
    def blocked(self) -> bool:
        return self.level is RiskLevel.BLOCKED

    def raise_to(self, level: RiskLevel, reason: str) -> None:
        self.reasons.append(reason)
        if level > self.level:
            self.level = level


def _words(words: str) -> re.Pattern[str]:
    return re.compile(r"(?<![a-z])(?:" + words + r")(?![a-z])", re.IGNORECASE)


HIGH_TARGET = _words(
    r"send|submit|pay(?:ment)?|purchase|buy(?: now)?|place order|check ?out|delete|remove|erase|empty recycle bin|"
    r"format|uninstall|install|publish|post|share|grant|allow access|transfer|confirm payment|reset|wipe|"
    r"overwrite|replace|sign up|subscribe|confirm order|yes, delete|permanently"
)
SECURITY_CONTEXT = _words(
    r"password|security|privacy|account|permissions?|firewall|defender|bitlocker|credential|sign-?in|"
    r"two-?factor|authenticator|vpn|windows update"
)
SECRET_FIELD = re.compile(
    r"pass(?:word|code|phrase)|\bpin\b|\botp\b|verification code|security code|\bcvv\b|\bcvc\b|secret|api[ _-]?key",
    re.I,
)
CAPTCHA = re.compile(
    r"captcha|not a robot|verify you are human|i am human|human verification|recaptcha|hcaptcha", re.I
)
UAC_TITLES = re.compile(r"user account control", re.I)
OVERWRITE_TITLES = re.compile(r"confirm save as|overwrite|replace|already exists|confirm file replace", re.I)
CHAT_OR_MAIL = re.compile(
    r"outlook|gmail|mail|inbox|compose|new message|slack|teams|discord|whatsapp|telegram|messenger|signal|linkedin|chat",
    re.I,
)
CHAT_PROCESSES = {
    "outlook.exe",
    "olk.exe",
    "teams.exe",
    "ms-teams.exe",
    "slack.exe",
    "discord.exe",
    "telegram.exe",
    "whatsapp.exe",
    "thunderbird.exe",
    "hxoutlook.exe",
    "signal.exe",
}
SHELL_PROCESSES = {
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "windowsterminal.exe",
    "wt.exe",
    "conhost.exe",
    "bash.exe",
    "wsl.exe",
    "mintty.exe",
    "powershell_ise.exe",
}
SENSITIVE_APPS = {"regedit.exe", "mmc.exe", "taskmgr.exe", "gpedit.msc", "services.msc", "secpol.msc"}
EDITOR_PROCESSES = {
    "notepad.exe",
    "winword.exe",
    "excel.exe",
    "powerpnt.exe",
    "code.exe",
    "wordpad.exe",
    "onenote.exe",
}
TOGGLE_TYPES = {"CheckBox", "RadioButton", "Slider", "ComboBox", "Spinner"}
SETTINGS_PROCESSES = {"systemsettings.exe", "control.exe", "windowssecurity.exe", "securityhealthsystray.exe"}

SECRET_TEXT = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
    re.compile(r"\b[A-Fa-f0-9]{32,64}\b"),
]
SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def luhn_valid(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            d -= 9 if d > 9 else 0
        total += d
    return total % 10 == 0


def looks_like_secret(text: str) -> bool:
    return any(p.search(text) for p in SECRET_TEXT)


def looks_like_pii(text: str) -> bool:
    if SSN.search(text):
        return True
    return any(luhn_valid(m.group()) for m in CARD.finditer(text))


def mask_text(text: str, keep: int = 0) -> str:
    """Mask typed content for logs/approvals when it looks sensitive."""
    if looks_like_secret(text) or looks_like_pii(text):
        return "•" * min(len(text), 12) + f" ({len(text)} characters, hidden)"
    return text if keep == 0 else text[:keep]


class PolicyEngine:
    def __init__(self, enable_confirmations: bool = True) -> None:
        self.enable_confirmations = enable_confirmations

    # --- main entry -------------------------------------------------------------
    def assess(self, action: ActionBase, ctx: ActionContext) -> RiskAssessment:
        result = RiskAssessment()
        window = ctx.window
        title = window.title if window else ""
        process = (window.process_name if window else "").lower()
        name = getattr(action, "action", "")

        # 1. Hard blocks: things the agent must never automate.
        if UAC_TITLES.search(title) or process == "consent.exe":
            result.raise_to(
                RiskLevel.BLOCKED, "User Account Control / secure desktop prompts must be handled by the user"
            )
        if CAPTCHA.search(title) or (ctx.target and CAPTCHA.search(ctx.target.name)):
            result.raise_to(RiskLevel.BLOCKED, "CAPTCHA / human-verification must be completed by the user")
        if process in SHELL_PROCESSES and name in {"type_text", "press_key", "keyboard_shortcut"}:
            result.raise_to(RiskLevel.BLOCKED, f"typing into a command shell ({process}) is not permitted")
        if title.strip().lower() == "run" and name in {"type_text", "press_key"}:
            result.raise_to(RiskLevel.BLOCKED, "the Windows Run dialog would execute arbitrary commands")
        if result.blocked:
            return self._finish(result)

        # 2. Per-action rules
        if isinstance(action, TypeTextAction):
            self._assess_typing(action, ctx, result)
        elif isinstance(action, PressKeyAction):
            self._assess_keys([normalize_key(action.key)], ctx, result)
        elif isinstance(action, KeyboardShortcutAction):
            self._assess_keys([normalize_key(k) for k in action.keys], ctx, result)
        elif isinstance(action, ClickElementAction | ClickAction | DoubleClickAction | RightClickAction):
            self._assess_click(action, ctx, result)
        elif isinstance(action, DragDropAction):
            if process == "explorer.exe":
                result.raise_to(
                    RiskLevel.MODERATE, "drag and drop in File Explorer can move or overwrite files"
                )
        elif isinstance(action, WindowAction) and action.action == "close_window":
            risky = title.startswith("*") or process in EDITOR_PROCESSES
            result.raise_to(
                RiskLevel.HIGH if risky else RiskLevel.MODERATE, "closing a window may discard unsaved work"
            )

        # 3. Sensitive tools are never driven without a look from the user.
        if process in SENSITIVE_APPS and name not in {"wait", "zoom", "scroll", "hover", "move_cursor"}:
            result.raise_to(RiskLevel.HIGH, f"{process} changes system configuration")

        # 4. Words in the model's own description can only raise risk (never lower it).
        text = f"{getattr(action, 'description', '')} {getattr(action, 'expected_result', '')}"
        if name in {
            "click_element",
            "click",
            "double_click",
            "press_key",
            "keyboard_shortcut",
        } and HIGH_TARGET.search(text):
            result.raise_to(RiskLevel.MODERATE, "the described action may be consequential")
        return self._finish(result)

    def _finish(self, result: RiskAssessment) -> RiskAssessment:
        result.requires_approval = (
            result.level is RiskLevel.HIGH
            or (result.level is RiskLevel.MODERATE and self.enable_confirmations)
        ) and not result.blocked
        return result

    # --- rules --------------------------------------------------------------------
    def _assess_typing(self, action: TypeTextAction, ctx: ActionContext, result: RiskAssessment) -> None:
        focus = ctx.last_target
        if focus and (
            focus.is_password or SECRET_FIELD.search(focus.name) or SECRET_FIELD.search(focus.automation_id)
        ):
            result.manual_entry_required = True
            result.raise_to(
                RiskLevel.BLOCKED, "this looks like a password / secret field - the user must type it"
            )
        if looks_like_secret(action.text):
            result.manual_entry_required = True
            result.raise_to(RiskLevel.BLOCKED, "the text looks like a credential or API key")
        elif looks_like_pii(action.text):
            result.raise_to(
                RiskLevel.HIGH, "the text looks like a card or government ID number (sensitive information)"
            )

    def _assess_keys(self, keys: list[str], ctx: ActionContext, result: RiskAssessment) -> None:
        keyset = set(keys)
        window = ctx.window
        title = window.title if window else ""
        process = (window.process_name if window else "").lower()
        if keyset >= {"alt", "f4"}:
            risky = title.startswith("*") or process in EDITOR_PROCESSES
            result.raise_to(
                RiskLevel.HIGH if risky else RiskLevel.MODERATE,
                "Alt+F4 closes the active window (unsaved work may be lost)",
            )
        if "delete" in keyset and "shift" in keyset:
            result.raise_to(RiskLevel.HIGH, "Shift+Delete permanently deletes files")
        elif keyset == {"delete"} and process == "explorer.exe":
            result.raise_to(RiskLevel.MODERATE, "Delete in File Explorer removes files (to the Recycle Bin)")
        if keyset & {"enter"} and self._is_messaging(ctx):
            result.raise_to(RiskLevel.HIGH, "Enter in a messaging/mail window usually sends the message")
        if keyset >= {"ctrl", "enter"} and self._is_messaging(ctx):
            result.raise_to(RiskLevel.HIGH, "Ctrl+Enter sends mail/messages")

    def _assess_click(self, action: ActionBase, ctx: ActionContext, result: RiskAssessment) -> None:
        target, window = ctx.target, ctx.window
        title = window.title if window else ""
        process = (window.process_name if window else "").lower()
        label = target.name if target else ""
        if target is not None:
            if HIGH_TARGET.search(label) or HIGH_TARGET.search(target.automation_id.replace("_", " ")):
                result.raise_to(
                    RiskLevel.HIGH, f"'{label or target.automation_id}' looks like a consequential control"
                )
            if OVERWRITE_TITLES.search(title) and re.fullmatch(
                r"\s*(yes|ok|replace|save|overwrite)\s*", label, re.I
            ):
                result.raise_to(RiskLevel.HIGH, "confirming a replace/overwrite dialog")
            if target.control_type in TOGGLE_TYPES and (
                process in SETTINGS_PROCESSES or SECURITY_CONTEXT.search(title)
            ):
                result.raise_to(RiskLevel.MODERATE, "this would change a setting")
            if re.search(r"^(on|off)$", label.strip(), re.I) and (
                process in SETTINGS_PROCESSES or SECURITY_CONTEXT.search(title)
            ):
                result.raise_to(RiskLevel.MODERATE, "toggling a system setting")
            if re.search(r"^(allow|yes|accept|agree|grant)\b", label.strip(), re.I) and re.search(
                r"permission|access|allow|privacy|consent", title, re.I
            ):
                result.raise_to(RiskLevel.HIGH, "granting an application permission")
            if re.fullmatch(r"\s*(next|finish|i agree|accept)\s*", label, re.I) and re.search(
                r"setup|install|wizard|license", title, re.I
            ):
                result.raise_to(RiskLevel.HIGH, "stepping through an installer")
        if isinstance(action, ClickElementAction) and action.click_type == "hover":
            return

    @staticmethod
    def _is_messaging(ctx: ActionContext) -> bool:
        window = ctx.window
        if window is None:
            return False
        return window.process_name.lower() in CHAT_PROCESSES or bool(CHAT_OR_MAIL.search(window.title))
