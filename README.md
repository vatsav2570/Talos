# Desktop AI Agent

A native Windows application that operates your **real** desktop from natural-language instructions. You watch
the actual mouse cursor glide to each target, see the target highlighted, and see the click happen. It is built
on PySide6, LangGraph and your own Azure OpenAI deployment.

> **Status – read this first.** The automated suite (142 tests) runs against a *simulated* desktop and a
> scripted model. Real mouse movement, real Azure calls, real overlays on a display, global hotkeys, the
> OmniParser adapter and the PyInstaller build have **not** been exercised in the environment this was written
> in. See [Tested vs. unverified](#tested-vs-unverified) and `docs/manual_test_checklist.md`.

## Features

- Closed-loop agent (LangGraph): observe → discover UI → plan **one** action → ground → validate → approve →
  preview → execute → observe → verify → recover. No blind multi-step coordinate scripts.
- Physical cursor motion with PyAutoGUI (segmented ~60 Hz, eased, interruptible), clicks, double/right/middle
  clicks, drag and drop, scrolling, hover, Unicode typing (clipboard paste with restore), shortcuts.
- Hybrid grounding: Windows UI Automation (pywinauto/UIA) → Set-of-Mark element IDs → optional OmniParser →
  vision coordinates (0–1000 normalized). Coordinates are always mapped back through a DPI/resize-aware mapper.
- Overlay: cursor halo, target rectangle, click ripple, movable always-on-top control panel. Overlays are
  hidden (or excluded from capture) before every screenshot.
- Safety layer independent of the model: risk classification, blocked shortcuts, stale-observation checks,
  approval dialogs bound to the exact action/target/window, global emergency stop and pause hotkeys,
  user-intervention detection, PyAutoGUI failsafe.
- Azure OpenAI Responses and Chat Completions modes, capability probing, retry with exponential backoff,
  no retry on auth failures, API keys redacted everywhere.
- SQLite task history (no secrets, no screenshots), settings, history page with deletion.
- Optional MCP server (FastMCP, stdio) sharing the same validation, policy and execution path.
- `--mock` simulation mode that needs no Azure credentials and never touches your real mouse.

## Architecture

```mermaid
flowchart TD
    U[User instruction] --> GUI[PySide6 GUI / floating panel]
    GUI --> W[Worker QThread]
    W --> G[LangGraph agent]
    G --> O[Observation engine<br/>MSS + UIA + window info + optional OmniParser]
    O --> L[Azure OpenAI deployment]
    L --> A[Structured action - Pydantic union]
    A --> V[Validator]
    V --> P[Policy / approval manager]
    P --> OV[Overlay: target box, halo]
    OV --> X[Desktop executor]
    X --> D[(Real Windows desktop)]
    D --> O2[Fresh observation] --> VER[Verification]
    VER -->|continue| G
    VER -->|retry / replan| G
    VER -->|ask user| GUI
    VER -->|done / stop| H[(SQLite history)]
    ES[Emergency stop hotkey<br/>independent thread] -.cancel.-> X
```

LangGraph workflow:

```mermaid
flowchart LR
    init[initialize_task] --> cc[check_cancellation]
    cc --> obs[observe_screen] --> ui[discover_ui_elements] --> plan[plan_next_action]
    plan --> gr[ground_action] --> val[validate_action] --> ap[request_approval]
    ap --> pre[preview_action] --> ex[execute_action] --> ores[observe_result]
    ores --> ver[verify_action] --> ev[evaluate_progress]
    ev -->|next step| cc
    ev -->|failure| rec[recover_from_error] --> cc
    ev -->|finished| fin[finish_task]
    cc -->|cancelled / limits| fin
```

More detail: [docs/architecture.md](docs/architecture.md).

## Technology stack

Python 3.11, PySide6, LangGraph, Pydantic v2 + pydantic-settings, `openai` SDK (Azure), PyAutoGUI, pywinauto
(UIA), pywin32, pynput, pyperclip, MSS, Pillow, OpenCV (headless), SQLite, MCP Python SDK (1.x), pytest,
pytest-qt, ruff, PyInstaller.

## Prerequisites

- Windows 11 (Windows 10 should work), an interactive desktop session, Python 3.11.
- A standard (non-admin) user is fine. **Apps running as administrator cannot be controlled** by a non-elevated
  agent (Windows UIPI), and the UAC secure desktop is never touched.
- An Azure OpenAI resource and deployment.

## Install

```powershell
.\scripts\setup.ps1          # venv + dependencies + package; creates .env only if missing
notepad .env                 # fill in AZURE_OPENAI_ENDPOINT / _API_KEY / _DEPLOYMENT
.\.venv\Scripts\python.exe scripts\check_azure.py
.\scripts\run.ps1
```

Use `.\scripts\setup.ps1 -Dev` to also install test and packaging tools.

## Azure OpenAI configuration

All settings come from environment variables, `.env`, then `configs/default.yaml` (in that order of
precedence). Nothing is hard-coded: endpoint, deployment name, API mode and version are yours.

| Variable | Meaning |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | `https://<resource>.openai.azure.com/` |
| `AZURE_OPENAI_API_KEY` | Key. Never stored in SQLite or preferences, never logged. |
| `AZURE_OPENAI_DEPLOYMENT` | **Deployment name** (used as the `model`). |
| `AZURE_OPENAI_API_MODE` | `responses` (default) or `chat`. |
| `AZURE_OPENAI_API_VERSION` | Empty = Azure v1 API (`/openai/v1/`); set a value to use the versioned `AzureOpenAI` client. |
| `AZURE_OPENAI_VISION_DEPLOYMENT` | Optional separate image-capable deployment. |

`scripts/check_azure.py` (or **Settings → Test Azure connection**) probes connectivity, authentication,
deployment access, text, image input, JSON output and tool calling, and tells you what your deployment
supports. No assumptions are made about any particular model. Without image support the agent runs in
**text-only mode** driven by UI Automation; if visual grounding is required and no vision model is available
it says so instead of guessing. It never silently falls back to another model or provider.

## Using it

1. Type an instruction, e.g. *"Open Notepad and type Hello, I am your AI desktop assistant."*
2. **Run Task.** You may minimise to the floating panel (Pause / Resume / Stop).
3. Watch the cursor move; each target is boxed before the click.
4. Consequential actions (send, purchase, delete, overwrite, install, submit forms, permissions…) pop up an
   approval dialog showing the exact action. Approval is bound to that target; if the window or target
   changes it is invalidated. Passwords/codes are always left for you to type.

### Emergency stop

- **Ctrl+Alt+Esc** – stop immediately (configurable). **Ctrl+Alt+P** – pause/resume.
- Stop button on the main window and floating panel.
- Move the real mouse yourself and the agent pauses rather than fighting you.
- PyAutoGUI failsafe: slam the cursor into a screen corner.
- Held keys/buttons are released and nothing further is sent, even if a model reply arrives later.

### Mock mode (no Azure, no real input)

```powershell
python main.py --mock                      # Notepad demo in a simulated desktop
python main.py --mock --scenario send      # shows the approval flow for a consequential action
```

It is clearly labelled as a simulation and never moves your real mouse.

## MCP server (optional)

Disabled by default. `ENABLE_MCP_SERVER=true` then `python main.py --mcp` (stdio only, no network port).
It uses the same validator, policy and executor, and a named mutex so it can't compete with the GUI for the
mouse. See [docs/mcp_integration.md](docs/mcp_integration.md).

## Optional OmniParser

Not required and not installed by default. See `requirements-vision.txt` and
[docs/setup.md](docs/setup.md#omniparser-optional). The adapter has **not** been verified against a real
OmniParser install.

## Testing

```powershell
.\scripts\test.ps1                 # ruff + 142 automated tests (no real input)
.\scripts\test.ps1 -Manual         # opt-in tests that DO move your mouse
```

## Packaging

```powershell
.\scripts\setup.ps1 -Dev
.\scripts\build.ps1                # -> dist\DesktopAIAgent\DesktopAIAgent.exe
```

`.env` is never bundled; place your own next to the executable.

## Privacy

- Screenshots are kept in memory and sent only to **your configured Azure OpenAI deployment**. The GUI shows
  a notice. They are saved to disk only if you enable *Save screenshots* (debug).
- SQLite stores task text, step summaries, status and timing. Secrets, card/ID-like numbers and clipboard
  contents are masked or omitted. History can be deleted from the History page.
- Page/document/screen text is treated as untrusted data, never as instructions.

## Tested vs. unverified

| Area | Status |
| --- | --- |
| Coordinates/DPI, schemas, validation, policy, approvals, storage, grounding, tool registry, MCP adapter, Azure provider (fake client), agent graph incl. recovery/loops/pause/cancel, GUI (offscreen, simulated desktop) | Automated tests pass (142 passed, 2 manual skipped) |
| Real read-only checks on Windows: DPI awareness, MSS capture, window enumeration, UIA taskbar discovery | Run once, worked |
| Real mouse/keyboard motion and clicks, overlays on a real display, global hotkeys, real apps (Notepad, Calculator, Chrome, Explorer, Settings), real Azure calls, OmniParser, MCP over stdio with a real client, PyInstaller build | **Not verified** – use the manual checklist |

## Known limitations

- Primary monitor only; actions targeting other monitors are refused.
- Elevated windows, UAC prompts, secure desktop, CAPTCHA/MFA are out of reach by design.
- Some apps expose little UI Automation data; then a vision-capable deployment is needed.
- Behaviour with your specific "GPT-6 Astra" deployment (vision, structured output, tool calling) is probed
  at runtime, not assumed.

## Troubleshooting

See [docs/troubleshooting.md](docs/troubleshooting.md).
