# Writing plugins

A plugin is a Python file in `%LOCALAPPDATA%\Sahayi\plugins`. Restart Sahayi to load
it. Files whose names start with `_` are skipped.

```python
from pathlib import Path

from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError, tool


@tool(risk=Risk.CHANGE)
def add_note(text: str) -> str:
    """Add a line to the user's notes file."""
    if not text.strip():
        raise ToolError("The note is empty.")
    with (Path.home() / "notes.txt").open("a", encoding="utf-8") as file:
        file.write(text + "\n")
    return "Note added"
```

## Rules

- Every argument needs a type hint. The docstring tells the model when to use the tool.
- Tool names must be unique, including among the built-in tools.
- Raise `ToolError` with a message that helps the model recover.
- Return text or JSON-friendly data. For an image, return
  `ToolResult(True, details, png_bytes)`.
- Set a longer limit with `@tool(timeout=300)`. The default is 60 seconds.

## Risk levels

| Level | Use it for | Asks first |
| --- | --- | --- |
| `Risk.SAFE` | Reading information | Never |
| `Risk.CHANGE` | Changes that are easy to undo | In "Every change" mode |
| `Risk.SENSITIVE` | Deleting, sending, buying, private data | Always |

`risk` can also be a function that receives the arguments and returns a level.

Plugins run with your full Windows permissions and are not sandboxed. Install only code
you trust. If a plugin fails to load, Settings shows the reason.