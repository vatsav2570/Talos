# Setup

## Standard install

```powershell
.\scripts\setup.ps1
notepad .env
.\.venv\Scripts\python.exe scripts\check_azure.py
.\scripts\run.ps1
```

`setup.ps1` finds Python 3.11+, creates `.venv`, installs `requirements.txt`, installs the package in editable
mode and copies `.env.example` to `.env` only if `.env` does not exist.

Direct launch: `python main.py` (real desktop) or `python main.py --mock` (simulation).

## Azure checklist

1. Endpoint: `https://<resource>.openai.azure.com/`.
2. `AZURE_OPENAI_DEPLOYMENT` is the *deployment name* shown in Azure AI Foundry, not the model family name.
3. `AZURE_OPENAI_API_MODE=responses` needs a deployment/region supporting the Responses API; else use `chat`.
4. Leave `AZURE_OPENAI_API_VERSION` empty for the v1 API; set it only if your resource requires a dated version.
5. If `check_azure.py` reports no image input, set `AZURE_OPENAI_VISION_DEPLOYMENT` or accept text-only mode.

## OmniParser (optional)

Only needed for GUI elements UI Automation cannot see. Requires a GPU for good speed and downloads weights.

1. Install PyTorch for your CUDA version from pytorch.org, then `pip install -r requirements-vision.txt`.
2. Clone Microsoft OmniParser and download its weights per its README.
3. Set `ENABLE_OMNIPARSER=true` and `OMNIPARSER_PATH=<clone dir>` in `.env`.
4. The compatibility check (`desktop_agent.perception.omniparser.check_compatibility`) lists what is missing.

This adapter is **unverified** against a real OmniParser install.

## Packaging

`.\scripts\setup.ps1 -Dev; .\scripts\build.ps1` produces `dist\DesktopAIAgent\`. The spec bundles `prompts/`,
`configs/`, `assets/` and Qt plugins; `.env` is excluded. Put your `.env` beside the exe. Verify on a clean
machine: the packaged build has not been run in the authoring environment.

## Windows-specific items needing verification on your machine

Per-monitor DPI at non-100% scaling, overlay click-through, `WDA_EXCLUDEFROMCAPTURE` (Windows 10 2004+),
global hotkeys (pynput), UIA trees of your apps, named mutex between GUI and MCP processes.
