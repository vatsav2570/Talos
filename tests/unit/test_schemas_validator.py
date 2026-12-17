import time

import pytest
from PIL import Image
from pydantic import ValidationError

from desktop_agent.llm.base import LLMBadResponse, extract_json
from desktop_agent.llm.schemas import (
    ClickAction,
    ClickElementAction,
    CompleteAction,
    TypeTextAction,
    parse_action,
)
from desktop_agent.models import Rect, UIElement, WindowInfo
from desktop_agent.perception.screenshot import Observation, ObservationStore
from desktop_agent.safety.keys import is_allowed_key, is_blocked_shortcut, normalize_key
from desktop_agent.safety.validator import ActionRejected, ActionValidator, ValidationContext

SCREEN = Rect(left=0, top=0, right=1920, bottom=1080)


def _obs(oid="obs_0001", hwnd=10, age=0.0):
    return Observation(
        observation_id=oid,
        timestamp=time.time() - age,
        image=Image.new("RGB", (64, 36)),
        region=SCREEN,
        screen=SCREEN,
        cursor=(0, 0),
        active_window=WindowInfo(hwnd=hwnd, title="App"),
        image_hash=0,
    )


def _ctx(obs=None, window_hwnd=10, elements=()):
    store = ObservationStore()
    if obs:
        store.add(obs)
    return ValidationContext(store, SCREEN, WindowInfo(hwnd=window_hwnd, title="App"), list(elements))


def _element(i=1):
    return UIElement(
        element_id=i, name="OK", control_type="Button", bounds=Rect(left=0, top=0, right=10, bottom=10)
    )


def test_spec_examples_parse():
    assert isinstance(
        parse_action(
            {
                "action": "click_element",
                "element_id": 12,
                "observation_id": "obs_0042",
                "description": "Click the Save button",
                "expected_result": "dialog",
                "confidence": 0.92,
            }
        ),
        ClickElementAction,
    )
    a = parse_action(
        {
            "action": "click",
            "coordinate_space": "normalized_1000",
            "x": 750,
            "y": 420,
            "observation_id": "obs_0042",
            "description": "Click the search bar",
            "expected_result": "focus",
            "confidence": 0.85,
        }
    )
    assert isinstance(a, ClickAction) and a.x == 750
    assert isinstance(
        parse_action({"action": "type_text", "text": "AI Engineer jobs", "description": "Enter query"}),
        TypeTextAction,
    )
    done = parse_action({"action": "complete", "summary": "Successfully opened Chrome."})
    assert isinstance(done, CompleteAction) and done.summary_text.startswith("Successfully")


@pytest.mark.parametrize(
    "bad",
    [
        {"action": "run_shell", "command": "dir"},
        {"action": "click", "description": "no coordinates"},
        {"action": "click_element"},
        {"action": "type_text", "text": ""},
        {"action": "scroll", "direction": "sideways"},
        {"action": "wait", "seconds": 9999},
        {"action": "keyboard_shortcut", "keys": ["ctrl"]},
        {"action": "click", "x": 1, "y": 1, "confidence": 5},
        {"action": "switch_window"},
        {},
    ],
)
def test_malformed_or_unsupported_actions_never_parse(bad):
    with pytest.raises(ValidationError):
        parse_action(bad)


def test_extra_fields_are_ignored_not_trusted():
    a = parse_action(
        {"action": "wait", "seconds": 1, "reasoning": "secret chain of thought", "shell": "rm -rf"}
    )
    assert not hasattr(a, "shell")


def test_extract_json_handles_fences_and_prose():
    assert extract_json('Sure!\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('text {"a": {"b": 2}} tail') == {"a": {"b": 2}}
    with pytest.raises(LLMBadResponse):
        extract_json("no json here")


def test_validator_accepts_fresh_observation_and_known_element():
    obs = _obs()
    ctx = _ctx(obs, elements=[_element()])
    ActionValidator().validate(
        parse_action({"action": "click_element", "element_id": 1, "observation_id": "obs_0001"}), ctx
    )


def test_validator_rejects_stale_observation_id():
    ctx = _ctx(_obs("obs_0002"), elements=[_element()])
    with pytest.raises(ActionRejected) as err:
        ActionValidator().validate(
            parse_action({"action": "click_element", "element_id": 1, "observation_id": "obs_0001"}), ctx
        )
    assert err.value.kind == "stale_observation"


def test_validator_rejects_old_observation_and_changed_window():
    with pytest.raises(ActionRejected):
        ActionValidator(max_observation_age=5).validate(
            parse_action({"action": "click", "x": 1, "y": 1}), _ctx(_obs(age=30))
        )
    with pytest.raises(ActionRejected) as err:
        ActionValidator().validate(
            parse_action({"action": "click", "x": 1, "y": 1}), _ctx(_obs(hwnd=10), window_hwnd=99)
        )
    assert "window changed" in str(err.value)


def test_validator_rejects_unknown_element_and_bad_coordinates():
    v = ActionValidator()
    with pytest.raises(ActionRejected):
        v.validate(
            parse_action({"action": "click_element", "element_id": 99}), _ctx(_obs(), elements=[_element()])
        )
    with pytest.raises(ActionRejected):
        v.validate(parse_action({"action": "click", "x": 1500, "y": 10}), _ctx(_obs()))
    with pytest.raises(ActionRejected):
        v.validate(
            parse_action({"action": "click", "coordinate_space": "screen_pixels", "x": 5000, "y": 10}),
            _ctx(_obs()),
        )


def test_validator_rejects_missing_observation():
    with pytest.raises(ActionRejected):
        ActionValidator().validate(parse_action({"action": "click", "x": 1, "y": 1}), _ctx(None))


def test_validator_keys_and_shortcuts():
    v, ctx = ActionValidator(), _ctx(None)
    v.validate(parse_action({"action": "press_key", "key": "Enter"}), ctx)
    v.validate(parse_action({"action": "keyboard_shortcut", "keys": ["ctrl", "l"]}), ctx)
    for bad in (
        {"action": "press_key", "key": "launchmail"},
        {"action": "keyboard_shortcut", "keys": ["win", "r"]},
        {"action": "keyboard_shortcut", "keys": ["ctrl", "alt", "delete"]},
        {"action": "keyboard_shortcut", "keys": ["ctrl", "shift", "esc"]},
    ):
        with pytest.raises(ActionRejected):
            v.validate(parse_action(bad), ctx)


def test_validator_text_limits():
    v = ActionValidator()
    with pytest.raises(ValidationError):
        parse_action({"action": "type_text", "text": "x" * 2001})
    with pytest.raises(ActionRejected):
        v.validate(parse_action({"action": "type_text", "text": "a\x07b"}), _ctx(None))


def test_key_normalisation():
    assert (
        normalize_key("Control") == "ctrl"
        and normalize_key("Return") == "enter"
        and normalize_key("Windows") == "win"
    )
    assert is_allowed_key("F5") and not is_allowed_key("f13")
    assert is_blocked_shortcut(["Win", "R"]) and not is_blocked_shortcut(["ctrl", "c"])
