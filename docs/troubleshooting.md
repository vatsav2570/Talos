# Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| **Authentication failed** (401) | Wrong key/endpoint. Not retried automatically. Re-check `.env`, run `check_azure.py`. |
| **Deployment not found** (404) | `AZURE_OPENAI_DEPLOYMENT` must be the deployment *name*. Check the resource/region. |
| **Unsupported API mode** | Switch `AZURE_OPENAI_API_MODE` between `responses` and `chat`, or set `AZURE_OPENAI_API_VERSION`. |
| **Image inputs unsupported** | Set `AZURE_OPENAI_VISION_DEPLOYMENT`, or use text-only (UI Automation) mode. |
| **Rate limited** (429) | Retried with exponential backoff and `Retry-After`. Raise quota or `MAX_LLM_RETRIES`. |
| **Cursor lands in the wrong place** | DPI/scale issue. Make sure the app starts through `main.py` (sets per-monitor DPI awareness before Qt). Only the primary monitor is supported. |
| **No UI elements found** | App has poor UIA support, or runs elevated. Use a vision deployment; run the agent elevated only if you accept the risk. |
| **Clicks ignored in some windows** | The target runs as administrator (UIPI). |
| **Agent stopped: failsafe** | Cursor reached a screen corner (PyAutoGUI failsafe). Intentional. |
| **Agent paused by itself** | You moved the mouse/pressed keys; resume from the panel. |
| **Hotkey does nothing** | Another app owns the combo, or the listener was not allowed. Change it in Settings. |
| **`ModuleNotFoundError`** | Re-run `setup.ps1`; use `.venv\Scripts\python.exe`. MCP must be `<2`. |
| **COM error "Cannot change thread mode"** | Something initialised COM as MTA first; start via `main.py`. |
| **"Desktop busy"** (MCP) | The GUI (or another MCP process) holds the control lock. |

Logs: `%LOCALAPPDATA%\DesktopAIAgent\logs` (rotating; secrets redacted). Enable *Save screenshots* only for debugging.
