# MCP integration

The MCP server exposes the desktop tools over **stdio only** (no network listener). It is off by default.

```powershell
$env:ENABLE_MCP_SERVER = "true"
.\.venv\Scripts\python.exe main.py --mcp
```

Tools: `capture_screen`, `get_active_window`, `get_ui_elements`, `move_cursor`, `click_element`, `click`,
`type_text`, `press_key`, `scroll`, `switch_window`, `stop_task`. `capture_screen` returns a JSON block plus an
MCP image.

Client configuration (Claude Desktop style):

```json
{
  "mcpServers": {
    "desktop-ai-agent": {
      "command": "C:\\path\\to\\agent\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\agent\\main.py", "--mcp"],
      "env": { "ENABLE_MCP_SERVER": "true" }
    }
  }
}
```

Guarantees: every mutating call goes through the same validator, policy and executor as the GUI agent;
consequential actions raise a native Yes/No prompt (default No) that the client cannot answer; a named mutex
(`Local\DesktopAIAgentControl`) prevents the MCP process and the GUI from driving the cursor at once (the
caller receives `busy`). Screenshots are returned to the connected MCP client, so only connect clients you
trust. The stdio transport itself is verified by unit tests of the adapter/server build only, not against a real
client.
