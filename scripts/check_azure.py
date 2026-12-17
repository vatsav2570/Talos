"""Check the Azure OpenAI configuration: connectivity, auth, deployment, text, images, JSON, tools.

Usage:  python scripts/check_azure.py
Reads the same settings as the app (.env / environment / configs/default.yaml). The API key is never printed.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    from desktop_agent.application import test_azure_connection
    from desktop_agent.config import get_settings

    settings = get_settings()
    print(f"Endpoint:   {settings.azure_openai_endpoint or '(not set)'}")
    print(f"Deployment: {settings.azure_openai_deployment or '(not set)'}")
    print(f"API mode:   {settings.azure_openai_api_mode}")
    print(f"Vision dep: {settings.azure_openai_vision_deployment or '(none - main deployment used)'}")
    print()
    report = test_azure_connection(settings)
    print(report)
    lines = report.splitlines()
    core_failed = any(
        line.startswith("[FAIL]")
        and not line.startswith(("[FAIL] Image", "[FAIL] Structured", "[FAIL] Tool"))
        for line in lines
    )
    return 1 if core_failed or "not configured" in report.lower() else 0


if __name__ == "__main__":
    raise SystemExit(main())
