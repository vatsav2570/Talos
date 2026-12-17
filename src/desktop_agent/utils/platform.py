"""Windows platform helpers: DPI awareness, app data folders, resource lookup."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path


def is_windows() -> bool:
    return sys.platform == "win32"


def project_root() -> Path:
    """Folder that contains prompts/, configs/ and (optionally) .env.

    - PyInstaller bundle: the bundle's data directory (``sys._MEIPASS``).
    - Source checkout: the first parent that contains ``prompts``.
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "prompts").is_dir():
            return parent
    return here.parents[3]


def env_file_path() -> Path:
    """`.env` lives next to the executable when frozen, otherwise in the project root."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / ".env"
    return project_root() / ".env"


def resource_path(*parts: str) -> Path:
    return project_root().joinpath(*parts)


def app_data_dir(override: str = "") -> Path:
    """Per-user writable data directory (database, logs)."""
    if override:
        path = Path(override)
    else:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / "DesktopAIAgent"
    path.mkdir(parents=True, exist_ok=True)
    return path


def enable_dpi_awareness() -> str:
    """Make the process per-monitor-v2 DPI aware *before* any GUI is created.

    Returns the mechanism that succeeded (for logging). With DPI awareness enabled,
    GetCursorPos, UI Automation rectangles, MSS and PyAutoGUI all use physical pixels.
    """
    if not is_windows():
        return "n/a"
    user32 = ctypes.windll.user32
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "per-monitor-v2"
    except (AttributeError, OSError):
        pass
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE == 2 ; returns S_OK (0) or E_ACCESSDENIED if already set
        result = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        if result in (0, 0x80070005):
            return "per-monitor"
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
        return "system"
    except (AttributeError, OSError):
        return "failed"
