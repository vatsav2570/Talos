# Architecture

## Layers

| Layer | Package | Responsibility |
| --- | --- | --- |
| GUI | `ui/` | Main window, floating panel, overlays, approval/input dialogs, history. Qt main thread only. |
| Worker | `ui/worker.py` | `QThread` running the LangGraph agent; events cross via `Signal(object)`. |
| Agent | `agent/` | `graph.py` (StateGraph), `nodes.py` (15 nodes), `router.py`, `planner.py`, `verification.py`, `recovery.py`. |
| Runtime | `runtime.py` | Composition root. `run_action` = observe → ground → validate → assess → approve → preview → recheck → execute. Shared by agent, tools and MCP. |
| Perception | `perception/` | MSS capture, coordinate mapper, UIA (pywinauto), grounding, set-of-mark, OmniParser. |
| Execution | `execution/` | Mouse (segmented, interruptible), keyboard, clipboard, windows, cancellation token, control lock. |
| Safety | `safety/` | Policy (risk), key allow/block lists, validator, approvals, emergency stop. |
| LLM | `llm/` | Azure provider (Responses/Chat), capability probe, schemas, mock providers. |
| Storage | `storage/` | SQLite, migrations, repository with sanitising. |
| Tools / MCP | `tools/`, `mcp/` | Typed tool registry; stdio MCP adapter. |

`DesktopBackend` bundles the OS-facing protocols (capturer, input, windows, UIA, clipboard). Real and mock
implementations are interchangeable, which is how the whole stack is tested without touching the desktop.

## Key invariants

1. The model only returns a validated `Action` (Pydantic discriminated union). Never code, never shell.
2. Every action passes `ActionValidator` (freshness, ranges, key allow-list, text length, element existence,
   window identity) and `Policy` (risk computed by the application, not the model).
3. Approvals are SHA-256 bound to action + target + point + window + observation id.
4. Cancellation is a thread-safe token checked before every action and inside movement/wait/typing; release
   callbacks free held keys/buttons. The emergency-stop listener does not depend on the graph.
5. Images never enter graph state or SQLite; observations live in an in-memory `ObservationStore`.
6. Coordinates: model image px / normalized 0–1000 / region-crop px → physical screen px via `CoordinateMapper`;
   Qt logical ↔ physical conversions are isolated in `coordinates.py`.

## Threading and COM

pywinauto is imported lazily on the worker thread; threads that touch UIA initialise COM as STA to match
comtypes. Dialogs requested from the worker use `concurrent.futures.Future` resolved on the Qt thread.
Overlays are hidden through a signal + acknowledgement event before each capture; the floating panel also uses
`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` with a hide fallback.

## Loop control

Limits: steps, wall-clock, LLM calls, retries, and repeated-ineffective-action detection (action + target +
screen hash). At most two user questions per stall. LangGraph `recursion_limit = max_steps*16 + 60`.
