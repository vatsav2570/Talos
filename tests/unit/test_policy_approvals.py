import pytest

from desktop_agent.llm.schemas import parse_action
from desktop_agent.models import Rect, UIElement, WindowInfo
from desktop_agent.safety.approvals import ApprovalDecision, ApprovalManager, ApprovalRequest, compute_binding
from desktop_agent.safety.policy import (
    ActionContext,
    PolicyEngine,
    RiskLevel,
    looks_like_pii,
    looks_like_secret,
    luhn_valid,
    mask_text,
)


def el(name, ctype="Button", **kw):
    return UIElement(
        element_id=1, name=name, control_type=ctype, bounds=Rect(left=10, top=10, right=110, bottom=50), **kw
    )


def win(title="App", process="app.exe"):
    return WindowInfo(hwnd=5, title=title, process_name=process)


def assess(action: dict, target=None, window=None, last=None, confirmations=True):
    return PolicyEngine(confirmations).assess(
        parse_action(action), ActionContext(window or win(), target, last)
    )


@pytest.mark.parametrize(
    "name",
    [
        "Send",
        "Submit order",
        "Place order",
        "Pay now",
        "Delete",
        "Install",
        "Publish",
        "Share",
        "Empty Recycle Bin",
        "Uninstall",
    ],
)
def test_consequential_controls_need_approval(name):
    r = assess({"action": "click_element", "element_id": 1}, el(name))
    assert r.level is RiskLevel.HIGH and r.requires_approval


@pytest.mark.parametrize(
    "name", ["Start", "Search", "OK", "File", "Settings", "Display", "Seven", "Sent Items", "Postcode"]
)
def test_ordinary_controls_are_allowed(name):
    r = assess({"action": "click_element", "element_id": 1}, el(name))
    assert r.level is RiskLevel.LOW and not r.requires_approval


def test_model_cannot_lower_risk_by_claiming_safe():
    r = assess(
        {
            "action": "click_element",
            "element_id": 1,
            "description": "totally safe harmless click",
            "confidence": 1.0,
        },
        el("Delete"),
    )
    assert r.requires_approval


def test_model_words_can_raise_risk_but_not_block():
    r = assess(
        {"action": "click_element", "element_id": 1, "description": "Click to send the message"}, el("Arrow")
    )
    assert r.level is RiskLevel.MODERATE and r.requires_approval


def test_confirmations_flag_only_relaxes_moderate_never_high():
    moderate = assess(
        {"action": "keyboard_shortcut", "keys": ["alt", "f4"]},
        window=win("Calculator", "calc.exe"),
        confirmations=False,
    )
    assert moderate.level is RiskLevel.MODERATE and not moderate.requires_approval
    high = assess({"action": "click_element", "element_id": 1}, el("Send"), confirmations=False)
    assert high.requires_approval


def test_settings_toggle_requires_approval_but_navigation_does_not():
    settings = win("Settings", "SystemSettings.exe")
    assert assess(
        {"action": "click_element", "element_id": 1}, el("Night light", "CheckBox"), settings
    ).requires_approval
    assert not assess(
        {"action": "click_element", "element_id": 1}, el("Display", "ListItem"), settings
    ).requires_approval


def test_overwrite_dialog_confirmation_is_high_risk():
    r = assess({"action": "click_element", "element_id": 1}, el("Yes"), win("Confirm Save As", "notepad.exe"))
    assert r.level is RiskLevel.HIGH


def test_enter_in_messaging_apps_needs_approval():
    r = assess({"action": "press_key", "key": "enter"}, window=win("Chat | Microsoft Teams", "ms-teams.exe"))
    assert r.level is RiskLevel.HIGH
    assert not assess(
        {"action": "press_key", "key": "enter"}, window=win("Untitled - Notepad", "notepad.exe")
    ).requires_approval


def test_destructive_keys_and_close():
    assert assess({"action": "keyboard_shortcut", "keys": ["shift", "delete"]}).level is RiskLevel.HIGH
    assert (
        assess(
            {"action": "close_window", "title_contains": "Doc"},
            window=win("*Untitled - Notepad", "notepad.exe"),
        ).level
        is RiskLevel.HIGH
    )
    assert assess(
        {"action": "close_window", "title_contains": "Calc"}, window=win("Calculator", "calc.exe")
    ).requires_approval


def test_uac_captcha_and_shells_are_blocked():
    assert assess(
        {"action": "press_key", "key": "enter"}, window=win("User Account Control", "consent.exe")
    ).blocked
    assert assess({"action": "click_element", "element_id": 1}, el("I'm not a robot"), win("Sign up")).blocked
    for proc in ("cmd.exe", "powershell.exe", "WindowsTerminal.exe"):
        assert assess({"action": "type_text", "text": "dir"}, window=win("Terminal", proc)).blocked
    assert assess({"action": "type_text", "text": "calc"}, window=win("Run", "explorer.exe")).blocked


def test_password_fields_require_manual_entry():
    r = assess({"action": "type_text", "text": "hunter2"}, last=el("Password", "Edit"))
    assert r.blocked and r.manual_entry_required
    r = assess({"action": "type_text", "text": "x"}, last=el("Login", "Edit", is_password=True))
    assert r.manual_entry_required


def test_secret_like_text_is_blocked_and_pii_needs_approval():
    assert assess(
        {"action": "type_text", "text": "sk-abcdefghijklmnopqrstuvwxyz123456"}
    ).manual_entry_required
    assert assess({"action": "type_text", "text": "4111 1111 1111 1111"}).level is RiskLevel.HIGH
    assert assess({"action": "type_text", "text": "123-45-6789"}).requires_approval
    assert not assess(
        {"action": "type_text", "text": "Hello, I am your AI desktop assistant"}
    ).requires_approval


def test_sensitive_text_helpers():
    assert luhn_valid("4111111111111111") and not luhn_valid("4111111111111112")
    assert looks_like_secret("AKIAABCDEFGHIJKLMNOP") and not looks_like_secret("hello world")
    assert looks_like_pii("my ssn 123-45-6789") and not looks_like_pii("call 555-1234")
    assert "4111" not in mask_text("4111 1111 1111 1111")


# --- approvals ------------------------------------------------------------------------------------
def _binding(action_dict, element=None, window=None, obs="obs_1", point=(5, 5)):
    return compute_binding(parse_action(action_dict), element, point, window or win(), obs)


def test_binding_changes_when_anything_approved_changes():
    base = {"action": "click_element", "element_id": 1}
    original = _binding(base, el("Send"))
    assert original == _binding(base, el("Send"))
    assert original != _binding(base, el("Send anyway"))  # different target
    assert original != _binding({"action": "click_element", "element_id": 2}, el("Send"))
    assert original != _binding(base, el("Send"), window=win("Other window"))
    assert original != _binding(base, el("Send"), obs="obs_2")
    assert original != _binding(base, el("Send"), point=(900, 5))
    moved = UIElement(
        element_id=1, name="Send", control_type="Button", bounds=Rect(left=500, top=10, right=600, bottom=50)
    )
    assert original != _binding(base, moved)


def test_confidence_does_not_affect_binding_but_text_does():
    a = {"action": "type_text", "text": "hello", "confidence": 0.1}
    b = {"action": "type_text", "text": "hello", "confidence": 0.99}
    assert _binding(a) == _binding(b)
    assert _binding(a) != _binding({"action": "type_text", "text": "hello!"})


def test_approval_manager_denies_without_handler_and_on_errors():
    request = ApprovalRequest("r1", "click", "x", "t", "w", "HIGH", (), binding="b")
    assert not ApprovalManager(None).request(request).granted

    def boom(_):
        raise RuntimeError("dialog crashed")

    assert not ApprovalManager(boom).request(request).granted


def test_approval_only_valid_for_exact_binding():
    decision = ApprovalDecision(True, "abc")
    assert ApprovalManager.still_valid(decision, "abc")
    assert not ApprovalManager.still_valid(decision, "abd")
    assert not ApprovalManager.still_valid(ApprovalDecision(False, "abc"), "abc")
