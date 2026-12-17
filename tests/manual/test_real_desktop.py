"""OPT-IN tests that drive the REAL desktop (move your real mouse, send real keys).

They never run by default. To run them:

    $env:DESKTOP_AGENT_MANUAL_TESTS = "1"
    .\\.venv\\Scripts\\python.exe -m pytest tests/manual -m manual -v -s

Keep your hands off the mouse and keyboard while they run. Slam the cursor into a screen corner
(PyAutoGUI failsafe) or press Ctrl+Alt+Esc to abort.
"""

from __future__ import annotations

import os
import sys

import pytest

pytestmark = [
    pytest.mark.manual,
    pytest.mark.skipif(os.environ.get("DESKTOP_AGENT_MANUAL_TESTS") != "1", reason="manual tests are opt-in"),
    pytest.mark.skipif(sys.platform != "win32", reason="requires Windows"),
]


@pytest.fixture
def real_backend():
    import desktop_agent.execution.input_backend as ib

    # The default autouse guard in tests/conftest.py forbids this; manual tests lift it explicitly.
    return ib.PyAutoGUIBackend()


def test_real_screen_capture_and_uia_see_the_taskbar():
    from desktop_agent.backend import create_real_backend
    from desktop_agent.utils.platform import enable_dpi_awareness

    enable_dpi_awareness()
    backend = create_real_backend()
    shot = backend.capturer.grab()
    assert shot.width > 0
    elements = backend.uia.get_elements(None)
    assert any("start" in e.name.lower() for e in elements)


def test_real_cursor_moves_visibly_and_ends_on_target(real_backend):
    from desktop_agent.execution.cancellation import CancellationToken
    from desktop_agent.execution.mouse import MouseController

    mouse = MouseController(real_backend, CancellationToken(), movement_duration=0.8)
    x0, y0 = real_backend.position()
    mouse.move_to(x0 + 200, y0 + 100)
    assert real_backend.position() == (x0 + 200, y0 + 100)
    mouse.move_to(x0, y0)
