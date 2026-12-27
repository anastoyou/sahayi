"""Shared helpers over native Windows APIs, used by several tools."""

from __future__ import annotations

import ctypes
import os
import time
from collections.abc import Callable

import pywintypes
import win32api
import win32con
import win32gui
import win32process
from win32more.Windows.Win32.Graphics.Dwm import DWMWA_CLOAKED, DwmGetWindowAttribute
from win32more.Windows.Win32.UI.Input.KeyboardAndMouse import (
    INPUT,
    INPUT_KEYBOARD,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    SendInput,
)

from .registry import ToolError

# Moves the app's own flyout away from a point. Set by the desktop app.
step_aside: Callable[[int, int], None] = lambda x, y: None

PER_MONITOR_AWARE_V2 = -4
TERMINAL_CLASSES = {
    "ConsoleWindowClass",
    "CASCADIA_HOSTING_WINDOW_CLASS",
    "mintty",
    "#32770",  # Standard dialogs, including the Run dialog
}


def enable_dpi_awareness() -> None:
    """Make coordinates match real screen pixels on scaled displays."""
    function = ctypes.windll.user32.SetProcessDpiAwarenessContext
    function.argtypes = [ctypes.c_void_p]
    function(PER_MONITOR_AWARE_V2)  # Fails harmlessly if it was already set


def is_cloaked(handle: int) -> bool:
    """True for windows Windows hides, such as suspended Store apps."""
    value = ctypes.c_int(0)
    DwmGetWindowAttribute(
        handle, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)
    )
    return bool(value.value)


def require_window(handle: int) -> int:
    if not win32gui.IsWindow(handle):
        raise ToolError(f"Window {handle} no longer exists. Call list_windows again.")
    return handle


def window_process_id(handle: int) -> int:
    return win32process.GetWindowThreadProcessId(handle)[1]


def require_other_window(handle: int) -> int:
    """The assistant must not operate its own settings or approval buttons."""
    if window_process_id(require_window(handle)) == os.getpid():
        raise ToolError(
            "That is the assistant's own window, which it may not operate. If it is "
            "in the way, minimize it with set_window_state."
        )
    return handle


def require_other_window_at(x: int, y: int) -> None:
    step_aside(x, y)
    handle = win32gui.WindowFromPoint((x, y))
    if handle:
        require_other_window(win32gui.GetAncestor(handle, win32con.GA_ROOT) or handle)


def runs_commands(handle: int) -> bool:
    """True when text typed into this window could run as a command."""
    return win32gui.GetClassName(handle) in TERMINAL_CLASSES


def focus(handle: int) -> None:
    """Bring a window to the front and confirm that it is there."""
    require_other_window(handle)
    if win32gui.IsIconic(handle):
        win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    for attempt in range(3):
        if win32gui.GetForegroundWindow() == handle:
            return
        if attempt:
            # Windows allows a focus change after recent keyboard input.
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        try:
            win32gui.SetForegroundWindow(handle)
        except pywintypes.error:
            pass
        time.sleep(0.15)
    if win32gui.GetForegroundWindow() != handle:
        raise ToolError(
            "Windows did not allow that window to come to the front. It may be "
            "running as administrator or have a dialog open."
        )


def send_text(text: str) -> None:
    """Type text in any language, independent of the keyboard layout."""
    encoded = text.replace("\r\n", "\n").replace("\n", "\r").encode("utf-16-le")
    units = [
        int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)
    ]
    for start in range(0, len(units), 50):
        chunk = units[start : start + 50]
        events = (INPUT * (len(chunk) * 2))()
        for index, unit in enumerate(chunk):
            for offset, flags in enumerate(
                (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
            ):
                event = events[index * 2 + offset]
                event.type = INPUT_KEYBOARD
                event.Anonymous.ki.wScan = unit
                event.Anonymous.ki.dwFlags = flags
        if SendInput(len(events), events, ctypes.sizeof(INPUT)) != len(events):
            raise ToolError("Windows blocked the keyboard input for this window.")
        time.sleep(0.01)