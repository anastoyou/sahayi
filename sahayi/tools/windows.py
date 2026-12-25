"""Find, arrange and close windows."""

from __future__ import annotations

from typing import Any, Literal

import psutil
import win32con
import win32gui

from sahayi.core import native
from sahayi.core.permissions import Risk
from sahayi.core.registry import tool

STATES = {
    "minimize": win32con.SW_MINIMIZE,
    "maximize": win32con.SW_MAXIMIZE,
    "restore": win32con.SW_RESTORE,
}


@tool()
def list_windows() -> list[dict[str, Any]]:
    """List open windows from front to back, with the handle other tools need."""
    handles: list[int] = []
    win32gui.EnumWindows(lambda handle, _: handles.append(handle) or True, None)
    foreground = win32gui.GetForegroundWindow()
    result = []
    for handle in handles:
        title = win32gui.GetWindowText(handle)
        if not title or not win32gui.IsWindowVisible(handle) or native.is_cloaked(handle):
            continue
        try:
            process = psutil.Process(native.window_process_id(handle)).name()
        except (psutil.Error, ValueError):
            process = "unknown"
        result.append(
            {
                "window": handle,
                "title": title,
                "process": process,
                "active": handle == foreground,
                "minimized": bool(win32gui.IsIconic(handle)),
                "rectangle": win32gui.GetWindowRect(handle),
            }
        )
    return result


@tool(risk=Risk.CHANGE)
def focus_window(window: int) -> str:
    """Bring a window to the front."""
    native.focus(window)
    return f"Active window: {win32gui.GetWindowText(window)}"


@tool(risk=Risk.CHANGE)
def set_window_state(
    window: int, state: Literal["minimize", "maximize", "restore"]
) -> str:
    """Minimize, maximize or restore a window."""
    win32gui.ShowWindow(native.require_window(window), STATES[state])
    return f"Requested: {state}"


@tool(risk=Risk.CHANGE)
def move_window(window: int, x: int, y: int, width: int, height: int) -> str:
    """Move and resize a window, in screen pixels."""
    native.require_window(window)
    if win32gui.IsZoomed(window) or win32gui.IsIconic(window):
        win32gui.ShowWindow(window, win32con.SW_RESTORE)
    win32gui.MoveWindow(window, x, y, max(width, 100), max(height, 100), True)
    return f"Window rectangle: {win32gui.GetWindowRect(window)}"


@tool(risk=Risk.CHANGE)
def close_window(window: int) -> str:
    """Ask a window to close. The app may first ask about unsaved work."""
    win32gui.PostMessage(native.require_window(window), win32con.WM_CLOSE, 0, 0)
    return "Close requested. Call list_windows to check whether it closed."