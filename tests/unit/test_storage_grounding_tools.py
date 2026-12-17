import sqlite3
import time

import pytest
from PIL import Image

from desktop_agent.execution.mock_desktop import notepad_scenario
from desktop_agent.models import Rect, UIElement
from desktop_agent.perception.grounding import GroundingEngine, GroundingError
from desktop_agent.perception.image_utils import dhash, diff_ratio, hamming
from desktop_agent.perception.omniparser import check_compatibility, merge_with_uia
from desktop_agent.perception.screenshot import Observation
from desktop_agent.perception.set_of_mark import annotate
from desktop_agent.storage.database import Database
from desktop_agent.storage.task_repository import TaskRepository, sanitize
from desktop_agent.tools.desktop_tools import build_registry

SCREEN = Rect(left=0, top=0, right=1920, bottom=1080)


def element(i, name, ctype="Button", box=(100, 100, 200, 140), **kw):
    return UIElement(
        element_id=i,
        name=name,
        control_type=ctype,
        bounds=Rect(left=box[0], top=box[1], right=box[2], bottom=box[3]),
        **kw,
    )


def obs(elements=()):
    return Observation(
        "obs_0001",
        time.time(),
        Image.new("RGB", (1920, 1080)),
        SCREEN,
        SCREEN,
        (0, 0),
        None,
        0,
        elements=list(elements),
    )


# --- grounding -------------------------------------------------------------------------------------
def test_element_grounding_uses_visible_centre():
    g = GroundingEngine()
    t = g.from_element([element(1, "Save")], 1, SCREEN)
    assert (t.x, t.y) == (150, 120) and t.source == "uia" and t.confidence == 1.0


def test_partially_offscreen_element_clicks_inside_screen():
    g = GroundingEngine()
    t = g.from_element([element(1, "Close", box=(1800, 10, 2100, 50))], 1, SCREEN)
    assert SCREEN.contains(t.x, t.y) and t.x >= 1800


@pytest.mark.parametrize(
    "kw,kind",
    [
        (dict(element_id=9), "not_found"),
        (dict(element_id=2), "disabled"),
        (dict(element_id=3), "out_of_screen"),
    ],
)
def test_element_grounding_errors(kw, kind):
    els = [element(1, "A"), element(2, "B", enabled=False), element(3, "C", box=(3000, 3000, 3100, 3100))]
    with pytest.raises(GroundingError) as err:
        GroundingEngine().from_element(els, kw["element_id"], SCREEN)
    assert err.value.kind == kind


def test_point_grounding_snaps_to_innermost_element_and_keeps_low_trust_otherwise():
    o = obs()
    els = [element(1, "Panel", "Pane", (0, 0, 800, 600)), element(2, "OK", box=(100, 100, 200, 140))]
    g = GroundingEngine(max_side=1920)
    inside = g.from_point(o, els, "screen_pixels", 150, 120)
    assert inside.element.name == "OK" and inside.source == "coordinates+uia"
    free = g.from_point(o, els, "normalized_1000", 900, 900)
    assert free.source == "coordinates" and free.confidence < 0.6 and free.element is None


def test_point_grounding_respects_mode_and_resize_mapping():
    o = obs()
    with pytest.raises(GroundingError):
        GroundingEngine("uia_only").from_point(o, [], "normalized_1000", 10, 10)
    g = GroundingEngine(max_side=960)  # model image is half size
    assert g.from_point(o, [], "image_pixels", 480, 270).x == 960
    with pytest.raises(GroundingError) as err:
        g.from_point(o, [], "normalized_1000", 1200, 5)
    assert err.value.kind == "out_of_screen"


def test_description_grounding_without_vision_reports_limitation():
    with pytest.raises(GroundingError) as err:
        GroundingEngine().from_description(obs(), [element(1, "Totally different")], "the blue logo")
    assert err.value.kind == "unavailable" and "vision" in str(err.value).lower()


def test_description_grounding_uses_unique_name_but_never_guesses_between_near_matches():
    t = GroundingEngine().from_description(obs(), [element(1, "Save"), element(2, "Cancel")], "Save")
    assert t.element.element_id == 1
    with pytest.raises(GroundingError):  # ambiguous: "Save" vs "Save as" and no vision to disambiguate
        GroundingEngine().from_description(obs(), [element(1, "Save"), element(2, "Save as")], "Save")


def test_find_elements_fuzzy_and_type_filter():
    els = [element(1, "Search box", "Edit"), element(2, "Search", "Button"), element(3, "Settings")]
    hits = GroundingEngine.find_elements(els, "search", control_type="Button")
    assert [e.element_id for e, _ in hits] == [2]
    assert GroundingEngine.find_elements(els, "settngs")[0][0].element_id == 3


def test_set_of_mark_draws_numbers_without_mutating_input():
    img = Image.new("RGB", (960, 540), (0, 0, 0))
    o = obs()
    mapper = o.mapper(960)
    out, drawn = annotate(
        img, [element(1, "A", box=(100, 100, 400, 300)), element(2, "tiny", box=(0, 0, 2, 2))], mapper
    )
    assert [e.element_id for e in drawn] == [1]
    assert out.getbbox() and not img.getbbox()


def test_omniparser_is_optional_and_reports_what_is_missing(tmp_path):
    problems = check_compatibility(str(tmp_path))
    assert problems and any("util/utils.py" in p for p in problems)
    assert check_compatibility("") == ["OMNIPARSER_PATH does not point at a directory"]
    uia = [element(1, "Save")]
    extra = [element(7, "Save", box=(100, 100, 200, 140)), element(8, "Icon", box=(500, 500, 540, 540))]
    merged = merge_with_uia(uia, extra)
    assert [e.name for e in merged] == ["Save", "Icon"] and merged[1].element_id == 2


def test_image_helpers_detect_change():
    a, b = Image.new("RGB", (640, 360), (10, 10, 10)), Image.new("RGB", (640, 360), (10, 10, 10))
    b.paste((250, 250, 250), (0, 0, 320, 360))
    assert hamming(dhash(a), dhash(a)) == 0
    assert diff_ratio(a, a) == 0 and diff_ratio(a, b) > 0.3


# --- storage -------------------------------------------------------------------------------------------
@pytest.fixture
def repo(tmp_path):
    return TaskRepository(Database(tmp_path / "t.db"))


def test_task_lifecycle_and_history_deletion(repo):
    tid = repo.create_task("Open Notepad")
    repo.add_action(tid, 1, "click_element", "Click Start", "ok", "verified", 120)
    repo.finish_task(tid, "completed", 1, "Done")
    row = repo.get_task(tid)
    assert (
        row["status"] == "completed"
        and row["total_steps"] == 1
        and row["final_summary"] == "Done"
        and row["completed_at"]
    )
    assert len(repo.list_actions(tid)) == 1
    repo.delete_task(tid)
    assert repo.get_task(tid) is None and repo.list_actions(tid) == [], "actions must cascade"
    repo.create_task("a"), repo.create_task("b")
    assert repo.clear_history() == 2


def test_parameterised_sql_resists_injection(repo):
    tid = repo.create_task("x'); DROP TABLE tasks;--")
    assert repo.get_task(tid)["instruction"].startswith("x')")
    assert repo.list_tasks()


def test_secrets_and_sensitive_content_are_not_stored(repo):
    tid = repo.create_task("log in with sk-abcdefghijklmnopqrstuvwxyz0123")
    assert "sk-" not in repo.get_task(tid)["instruction"]
    repo.add_action(tid, 1, "type_text", "typed 4111 1111 1111 1111", "ok", "n/a", 1)
    assert "4111" not in repo.list_actions(tid)[0]["action_description"]
    with pytest.raises(ValueError):
        repo.set_setting("azure_openai_api_key", "x")
    with pytest.raises(ValueError):
        repo.set_setting("password", "x")
    repo.set_setting("emergency_stop_hotkey", "ctrl+alt+esc")
    assert repo.get_setting("emergency_stop_hotkey") == "ctrl+alt+esc"
    assert sanitize("api_key=abcdef123456 here").count("abcdef123456") == 0


def test_migrations_are_idempotent_and_versioned(tmp_path):
    path = tmp_path / "m.db"
    assert Database(path).version == 1
    assert Database(path).version == 1
    conn = sqlite3.connect(path)
    assert {r[0] for r in conn.execute("select name from sqlite_master where type='table'")} >= {
        "tasks",
        "actions",
        "settings",
    }


def test_purge_old_history(repo):
    tid = repo.create_task("old")
    repo.db.connection().execute(
        "UPDATE tasks SET created_at='2000-01-01T00:00:00+00:00', status='completed' WHERE id=?", (tid,)
    )
    repo.create_task("new")
    assert repo.purge_older_than(30) == 1 and len(repo.list_tasks()) == 1


# --- tool registry ------------------------------------------------------------------------------------------
@pytest.fixture
def tools(fast_settings):
    from tests.conftest import make_runtime  # noqa: PLC0415

    desktop = notepad_scenario()
    runtime = make_runtime(fast_settings, desktop)
    return build_registry(runtime), desktop, runtime


def test_registry_exposes_every_required_tool(tools):
    registry, _, _ = tools
    required = {
        "capture_screen",
        "capture_active_window",
        "get_screen_size",
        "get_cursor_position",
        "get_active_window",
        "list_open_windows",
        "get_ui_elements",
        "find_ui_element",
        "move_cursor",
        "click",
        "double_click",
        "right_click",
        "hover",
        "drag_and_drop",
        "scroll",
        "click_element",
        "type_text",
        "press_key",
        "keyboard_shortcut",
        "switch_window",
        "focus_window",
        "maximize_window",
        "minimize_window",
        "restore_window",
        "close_window",
        "wait",
        "request_user_input",
        "report_task_complete",
        "report_task_failure",
    }
    assert required <= set(registry.names())
    assert not {"run_shell", "execute_python", "powershell", "delete_file", "write_file"} & set(
        registry.names()
    )
    for spec in registry.specs():
        assert spec.description and spec.json_schema()["type"] == "object"


def test_tools_observe_then_act_through_the_safety_pipeline(tools):
    registry, desktop, _ = tools
    shot = registry.call("capture_screen", {})
    assert shot.ok and shot.image is not None and shot.data["observation_id"] == "obs_0001"
    found = registry.call("find_ui_element", {"query": "start", "refresh": False})
    assert found.ok
    eid = found.data["matches"][0]["element_id"]
    clicked = registry.call("click_element", {"element_id": eid, "description": "open start"})
    assert clicked.ok, clicked.message
    assert desktop.current == "start_menu"
    assert registry.call("get_screen_size", {}).data["width"] == 1280


def test_tools_reject_bad_arguments_stale_observations_and_blocked_keys(tools):
    registry, desktop, _ = tools
    assert not registry.call("click", {"x": 10}).ok  # missing y / target
    assert not registry.call("nope", {}).ok
    assert (
        "stale" in registry.call("click", {"x": 100, "y": 100}).message.lower()
        or not registry.call("click", {"x": 100, "y": 100}).ok
    )
    registry.call("capture_screen", {})
    blocked = registry.call("keyboard_shortcut", {"keys": ["win", "r"]})
    assert not blocked.ok and "not permitted" in blocked.message
    assert not any(e[0] in {"hotkey", "press"} for e in desktop.input.events)


def test_tool_click_with_old_observation_id_is_rejected(tools):
    registry, desktop, _ = tools
    registry.call("capture_screen", {})
    registry.call("capture_screen", {})
    result = registry.call("click", {"x": 100, "y": 100, "observation_id": "obs_0001"})
    assert not result.ok and "obs_0001" in result.message
    assert not [e for e in desktop.input.events if e[0] == "click"]


def test_terminal_report_tools(tools):
    registry, _, _ = tools
    done = registry.call("report_task_complete", {"summary": "ok"})
    assert done.ok and done.terminal
    assert not registry.call("report_task_failure", {"reason": "cannot"}).ok
