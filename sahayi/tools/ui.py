"""Read and operate the controls inside apps through UI Automation."""

from __future__ import annotations

import time
from collections import deque
from typing import Any

from pywinauto import Desktop

from sahayi.core import native
from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError, tool

from .input import label_risk

MAX_ELEMENTS = 300
MAX_SECONDS = 15
MAX_ID = 40
_elements: dict[int, Any] = {}
_labels: dict[int, str] = {}
_next_id = 1


def _element(element: int) -> Any:
    if element not in _elements:
        raise ToolError("Unknown element. Call inspect_window again.")
    return _elements[element]


def _click_risk(arguments: dict[str, Any]) -> Risk:
    return label_risk(_labels.get(arguments["element"], ""))


@tool()
def inspect_window(window: int, search: str = "") -> str:
    """List the buttons, fields, menus and text in a window, with element numbers.

    Each line has the number, type, "name", #id and center x,y. Numbers from an earlier
    call stop working after each new call. Use search to get a short list.
    """
    global _next_id
    native.require_other_window(window)
    _elements.clear()
    _labels.clear()
    root = Desktop(backend="uia").window(handle=window).wrapper_object()
    queue = deque([root])
    deadline = time.monotonic() + MAX_SECONDS
    rows: list[str] = []
    while queue and len(rows) < MAX_ELEMENTS and time.monotonic() < deadline:
        item = queue.popleft()
        try:
            info = item.element_info
            name = info.name or ""
            kind = info.control_type or ""
            identifier = info.automation_id or ""
            box = item.rectangle()
            enabled = item.is_enabled()
            queue.extend(item.children())
        except Exception:
            continue  # Controls can disappear while the window is being read
        if not name and not identifier:
            continue
        if search.casefold() not in f"{name} {kind} {identifier}".casefold():
            continue
        number, _next_id = _next_id, _next_id + 1
        _elements[number] = item
        _labels[number] = f"{name} {identifier}"
        row = f'{number} {kind} "{" ".join(name.split())[:200]}"'
        # Some apps use long internal names as ids. They matter only without a name.
        if identifier and (not name or len(identifier) <= MAX_ID):
            row += f" #{identifier[-MAX_ID:]}"
        row += f" {(box.left + box.right) // 2},{(box.top + box.bottom) // 2}"
        rows.append(row if enabled else row + " disabled")
    if queue:
        rows.append("[The list is not complete. Use search.]")
    return "\n".join(rows) or "Nothing found."


@tool(risk=_click_risk)
def click_element(element: int) -> str:
    """Activate a control listed by inspect_window."""
    item = _element(element)
    if not item.is_enabled():
        raise ToolError("That control is disabled.")
    for interface, method in (
        ("iface_invoke", "Invoke"),
        ("iface_toggle", "Toggle"),
        ("iface_selection_item", "Select"),
        ("iface_expand_collapse", "Expand"),
    ):
        try:
            pattern = getattr(item, interface)
        except Exception:
            continue  # This control does not support the pattern
        getattr(pattern, method)()
        return f"Activated {_labels[element].strip()[:100]}"
    native.focus(item.top_level_parent().handle)
    item.click_input()
    return f"Clicked {_labels[element].strip()[:100]}"


@tool(risk=Risk.CHANGE)
def set_element_text(element: int, text: str) -> str:
    """Replace the text in a field listed by inspect_window."""
    item = _element(element)
    try:
        pattern = item.iface_value
    except Exception as exc:
        raise ToolError(
            "This control does not accept text directly. Click it, then use type_text."
        ) from exc
    if pattern.CurrentIsReadOnly:
        raise ToolError("That field is read-only.")
    pattern.SetValue(text)
    return "Text set"


@tool()
def read_element(element: int) -> str:
    """Read the full text or value of a control listed by inspect_window."""
    item = _element(element)
    try:
        return item.iface_value.CurrentValue
    except Exception:
        pass
    try:
        return item.iface_text.DocumentRange.GetText(20000)
    except Exception:
        return item.element_info.name or ""