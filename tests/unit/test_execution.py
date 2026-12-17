import threading
import time

import pytest

from desktop_agent.execution.cancellation import CancellationToken, TaskCancelled, UserIntervention
from desktop_agent.execution.clipboard import MemoryClipboard
from desktop_agent.execution.input_backend import MockInputBackend
from desktop_agent.execution.keyboard import KeyboardController, needs_clipboard
from desktop_agent.execution.mouse import MouseController, ease_in_out_quad
from desktop_agent.safety.emergency_stop import EmergencyStop, to_pynput_hotkey


def make(duration=0.1):
    backend, token = MockInputBackend(), CancellationToken()
    return backend, token, MouseController(backend, token, movement_duration=duration)


def test_mouse_moves_smoothly_and_ends_exactly_on_target():
    backend, _, mouse = make(0.15)
    mouse.move_to(900, 500)
    moves = [e for e in backend.events if e[0] == "move"]
    assert len(moves) > 5, "movement must be segmented, not a teleport"
    assert backend.pos == (900, 500)
    xs = [m[1] for m in moves]
    assert xs == sorted(xs) or xs == sorted(xs, reverse=True), "path must be monotonic along x"


def test_easing_endpoints():
    assert (
        ease_in_out_quad(0) == 0 and ease_in_out_quad(1) == 1 and ease_in_out_quad(0.5) == pytest.approx(0.5)
    )


def test_cancel_during_movement_stops_quickly_and_releases_buttons():
    backend, token, mouse = make(2.0)
    backend.pos = (0, 0)
    mouse.mouse_down("left")
    threading.Timer(0.1, lambda: token.emergency_stop("hotkey")).start()
    started = time.perf_counter()
    with pytest.raises(TaskCancelled):
        mouse.move_to(1800, 1000)
    assert time.perf_counter() - started < 1.2, "must stop well before the 2.0 s movement would finish"
    assert not backend.pressed_buttons, "held mouse button must be released on stop"
    assert token.emergency_stopped


def test_user_moving_mouse_raises_intervention():
    backend, _, mouse = make(0.3)
    mouse.move_to(300, 300)

    original_move = backend.move_to
    calls = {"n": 0}

    def hijacked(x, y):
        calls["n"] += 1
        original_move(x, y)
        if calls["n"] == 3:
            backend.pos = (1500, 900)  # the user grabs the mouse

    backend.move_to = hijacked
    with pytest.raises(UserIntervention):
        mouse.move_to(1000, 600)


def test_drag_always_releases_button_even_on_cancel():
    backend, token, mouse = make(0.05)
    threading.Timer(0.12, token.cancel).start()
    with pytest.raises(TaskCancelled):
        mouse.drag((100, 100), (800, 800))
    assert not backend.pressed_buttons


def test_scroll_direction_and_amount():
    backend, _, mouse = make()
    mouse.scroll(-5)
    assert sum(e[1] for e in backend.events if e[0] == "scroll") == -5 * 120
    backend.events.clear()
    mouse.scroll(2, horizontal=True)
    assert sum(e[1] for e in backend.events if e[0] == "hscroll") == 240


def test_pause_blocks_then_resume_continues_and_cancel_wakes_waiters():
    token = CancellationToken()
    token.pause()
    done = threading.Event()
    threading.Thread(target=lambda: (token.checkpoint(), done.set())).start()
    assert not done.wait(0.2)
    token.resume()
    assert done.wait(1)
    token.pause()
    errors = []

    def waiter():
        try:
            token.checkpoint()
        except TaskCancelled:
            errors.append(1)

    t = threading.Thread(target=waiter)
    t.start()
    token.cancel()
    t.join(1)
    assert errors == [1]


def test_token_sleep_is_interruptible_and_reset_clears_emergency():
    token = CancellationToken()
    threading.Timer(0.1, token.cancel).start()
    start = time.perf_counter()
    with pytest.raises(TaskCancelled):
        token.sleep(5)
    assert time.perf_counter() - start < 1
    token.emergency_stop()
    assert token.emergency_stopped
    token.reset()
    assert not token.is_cancelled and not token.emergency_stopped


def test_keyboard_uses_keys_for_ascii_and_clipboard_for_unicode():
    backend, token, clipboard = MockInputBackend(), CancellationToken(), MemoryClipboard()
    clipboard.text = "user's clipboard"
    kb = KeyboardController(backend, clipboard, token)
    assert kb.type_text("Hello world") == "keys"
    assert "".join(e[1] for e in backend.events if e[0] == "write") == "Hello world"
    backend.events.clear()
    assert kb.type_text("héllo 你好") == "clipboard"
    assert ("hotkey", "ctrl", "v") in backend.events
    assert clipboard.text == "user's clipboard", "the user's clipboard must be restored"
    assert needs_clipboard("a\nb") and needs_clipboard("x" * 500) and not needs_clipboard("plain")


def test_keyboard_release_all_lifts_modifiers():
    backend, token, clipboard = MockInputBackend(), CancellationToken(), MemoryClipboard()
    KeyboardController(backend, clipboard, token)
    token.cancel()
    released = {e[1] for e in backend.events if e[0] == "key_up"}
    assert {"ctrl", "shift", "alt", "win"} <= released


def test_hotkey_parsing():
    assert to_pynput_hotkey("Ctrl+Alt+Esc") == "<ctrl>+<alt>+<esc>"
    assert to_pynput_hotkey("ctrl + shift + p") == "<ctrl>+<shift>+p"
    assert to_pynput_hotkey("Ctrl+F9") == "<ctrl>+<f9>"
    for bad in ("esc", "ctrl+nonsense"):
        with pytest.raises(ValueError):
            to_pynput_hotkey(bad)


def test_emergency_stop_triggers_token_without_the_agent_loop():
    token = CancellationToken()
    called = []
    stop = EmergencyStop(token, on_stop=lambda: called.append("stop"), on_pause_toggle=called.append)
    stop.trigger_stop()
    assert token.is_cancelled and token.emergency_stopped and called == ["stop"]
    stop.toggle_pause()  # ignored after a stop
    assert called == ["stop"]
    fresh = CancellationToken()
    p = EmergencyStop(fresh, on_pause_toggle=called.append)
    p.toggle_pause()
    p.toggle_pause()
    assert called[1:] == [True, False] and not fresh.is_paused
