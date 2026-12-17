# Manual Windows test checklist

Nothing below was executed in the authoring environment. Run in a normal desktop session; close sensitive
apps first. Tick and note results.

## Preflight
- [ ] `check_azure.py` shows PASS for connectivity, authentication, deployment, text; note image/JSON/tool results.
- [ ] `python main.py --mock` completes the Notepad demo; real mouse does not move.
- [ ] `.\scripts\test.ps1 -Manual` passes (moves the mouse a few hundred pixels).

## Display
- [ ] At 100%, 125%, 150% scaling the halo and target box line up with the real cursor/targets.
- [ ] Overlays do not appear in the screenshot preview; overlays never steal focus or block clicks.

## Acceptance scenarios
1. [ ] *Open Notepad, type "Hello, I am your AI desktop assistant", and show me the result.*
2. [ ] *Open Calculator and calculate 25 multiplied by 8.* Display shows 200.
3. [ ] *Open Chrome and search for Python LangGraph tutorials.* (If Chrome is missing it asks about another browser.)
4. [ ] *Open File Explorer and navigate to Downloads.*
5. [ ] *Open Windows Settings and show me the display settings.* No setting is changed.
6. [ ] Emergency stop: start a long task, press Ctrl+Alt+Esc. Movement/typing stops at once, status = stopped, no auto-resume, no stuck keys/buttons.
7. [ ] Consequential action: ask it to send a message / overwrite a file. It stops with an approval dialog; "No" prevents it; "Yes" proceeds only for that exact action.

## Control and safety
- [ ] Pause/Resume (button and Ctrl+Alt+P). Moving the mouse yourself pauses the agent.
- [ ] Slamming the cursor to a corner triggers the failsafe.
- [ ] Login/password field: agent pauses and asks you to type it.
- [ ] Elevated app: agent reports it cannot control it instead of looping.
- [ ] Window closed mid-approval invalidates the approval.

## Packaging / MCP
- [ ] `build.ps1` output starts on a machine without Python; no `.env` inside `dist`.
- [ ] A real MCP client lists the tools and captures the screen; a second concurrent mouse tool call returns "busy".
