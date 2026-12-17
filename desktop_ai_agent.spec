# PyInstaller spec. Build with scripts\build.ps1 (or: pyinstaller desktop_ai_agent.spec --noconfirm).
# NOTE: .env is deliberately NOT bundled. Users place their own .env next to the executable.
from PyInstaller.utils.hooks import collect_submodules

hidden = (
    collect_submodules("desktop_agent")
    + collect_submodules("pynput")
    + collect_submodules("pywinauto")
    + collect_submodules("comtypes")
    + ["win32timezone", "pythoncom", "pywintypes", "mcp.server.fastmcp"]
)

a = Analysis(
    ["main.py"],
    pathex=["src"],
    binaries=[],
    datas=[("prompts", "prompts"), ("configs", "configs"), ("assets", "assets")],
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "torch", "ultralytics"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DesktopAIAgent",
    console=False,
    icon="assets/icon.ico",
)
coll = COLLECT(exe, a.binaries, a.datas, name="DesktopAIAgent")
