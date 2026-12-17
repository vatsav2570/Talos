"""Launcher: ``python main.py`` (GUI), ``python main.py --mock`` (simulation), ``python main.py --mcp``."""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from desktop_agent.application import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
