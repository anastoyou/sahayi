# Architecture

```
Interface (sahayi/web, in a WebView2 window)
    |  HTTP and WebSocket, this PC only, random token
Server (sahayi/server.py)
    |
Agent (core/agent.py) ---- AI service (core/providers.py)
    |
Tool registry (core/registry.py) ---- Permission gate (core/permissions.py)
    |
Tools (sahayi/tools/*.py) and user plugins
```

| File | Responsibility |
| --- | --- |
| `sahayi/__main__.py` | App window, single instance, Ctrl+Alt+Q |
| `sahayi/server.py` | Local API, live events, approvals, voice sessions |
| `core/agent.py` | Model and tool loop, history trimming, stopping |
| `core/providers.py` | AI services and readable error messages |
| `core/gateway.py` | Personal AI gateway: tool calls carried as tagged text |
| `core/link.py` | Finds the gateway from another PC through its Neon database |
| `share.py` | Prepares the files for other PCs |
| `core/registry.py` | Tool schemas, validation, time limits, plugins |
| `core/permissions.py` | Risk levels and approval rules |
| `core/memory.py` | Facts and chats in SQLite |
| `core/voice.py` | Recording, speech recognition, spoken replies |
| `core/native.py` | Shared Windows API helpers |

## How a task runs

1. The message is saved and sent to the model with the tool schemas.
2. The model answers, or asks for tools.
3. Each call is validated, given a risk level and, if needed, shown for approval.
4. Results and errors go back to the model, which continues or tries another way.
5. The loop ends with an answer, a stop, or the step limit in Settings.

Ordinary tools share one worker thread because COM and browser objects belong to the
thread that created them. After a time limit, later tools get a new worker.
Screenshots stay in working memory only while a task runs.

## Choosing how to control an app

The model is told to prefer direct tools, then UI Automation, then screenshots with
mouse clicks. Direct methods do not depend on where things appear on the screen.

## Reference projects

| Project | Role here |
| --- | --- |
| microsoft/win32metadata | Source of the definitions inside win32more |
| ynkdir/py-win32more | `SendInput` and window APIs |
| mhammond/pywin32 | Windows, shell, services, clipboard, credentials, COM |
| pywinauto/pywinauto | UI Automation |
| microsoft/windows-rs | Reference only, because it is for Rust |

The requested `rodrigocfd/win32more` address does not exist. `ynkdir/py-win32more` is
the project published as `win32more` on PyPI.