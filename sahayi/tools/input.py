"""Keyboard and mouse input."""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal

import win32api
import win32con
import win32gui
from pydantic import Field

from sahayi.core import native
from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError, tool

KEYS = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "plus": 0xBB, "minus": 0xBD,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "nexttrack": 0xB0, "previoustrack": 0xB1, "playpause": 0xB3,
    **{f"f{number}": 0x6F + number for number in range(1, 25)},
}
EXTENDED = {0x5B, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28}
BUTTONS = {
    "left": (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP),
    "right": (win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP),
    "middle": (win32con.MOUSEEVENTF_MIDDLEDOWN, win32con.MOUSEEVENTF_MIDDLEUP),
}
MEDIA_KEYS = {
    "volumemute", "volumedown", "volumeup", "nexttrack", "previoustrack",
    "playpause", "printscreen",
}
RISKY_WORDS = (
    "delete", "remove", "erase", "format", "uninstall", "reset", "send", "submit",
    "post", "publish", "buy", "pay", "order", "purchase", "transfer", "confirm",
    "allow", "install", "sign out", "shut down", "restart",
    "ഇല്ലാതാക്ക", "നീക്കം", "അയയ്ക്ക", "വാങ്ങ", "പണമടയ്ക്ക", "സ്ഥിരീകരി",
)


def label_risk(label: str) -> Risk:
    """Buttons that send, buy or delete need approval."""
    text = label.casefold()
    return Risk.SENSITIVE if any(w in text for w in RISKY_WORDS) else Risk.CHANGE


def _typing_risk(arguments: dict[str, Any]) -> Risk:
    return (
        Risk.SENSITIVE if native.runs_commands(arguments["window"]) else Risk.CHANGE
    )


def _split_keys(keys: str) -> list[str]:
    return [part.strip().lower() for part in keys.split("+") if part.strip()]


def _keys_risk(arguments: dict[str, Any]) -> Risk:
    if "delete" in _split_keys(arguments["keys"]):
        return Risk.SENSITIVE
    window = arguments["window"] or win32gui.GetForegroundWindow()
    if window and native.runs_commands(window):
        return Risk.SENSITIVE
    return Risk.CHANGE


def _is_system_shortcut(names: list[str]) -> bool:
    """Shortcuts that Windows handles itself, whichever window is in front."""
    return "win" in names or names == ["alt", "tab"] or set(names) <= MEDIA_KEYS


def _key_code(name: str) -> int:
    if name in KEYS:
        return KEYS[name]
    if len(name) == 1:
        code = win32api.VkKeyScan(name)
        if code != -1:
            return code & 0xFF
    raise ToolError(f"Unknown key: {name!r}")


@tool(risk=_typing_risk)
def type_text(window: int, text: str) -> str:
    """Type text in any language into a window, at its current text cursor."""
    native.focus(window)
    native.send_text(text)
    return f"Typed {len(text)} characters"


@tool(risk=_keys_risk)
def press_keys(
    keys: Annotated[str, Field(description="For example ctrl+s, alt+tab or enter")],
    window: Annotated[
        int, Field(description="Window to receive the keys, or 0 for a global shortcut")
    ] = 0,
) -> str:
    """Press a key or a keyboard shortcut."""
    names = _split_keys(keys)
    codes = [_key_code(name) for name in names]
    if not codes:
        raise ToolError("No keys were given.")
    if window:
        native.focus(window)
    elif not _is_system_shortcut(names):
        front = win32gui.GetForegroundWindow()
        if front:
            native.require_other_window(front)
    _press(codes)
    return f"Pressed {keys}"


def send_keys(keys: str) -> None:
    """Press a shortcut in whichever window is in front."""
    _press([_key_code(name) for name in _split_keys(keys)])


def _press(codes: list[int]) -> None:
    pressed = []
    try:
        for code in codes:
            flags = win32con.KEYEVENTF_EXTENDEDKEY if code in EXTENDED else 0
            win32api.keybd_event(code, win32api.MapVirtualKey(code, 0), flags, 0)
            pressed.append((code, flags))
            time.sleep(0.02)
    finally:
        for code, flags in reversed(pressed):
            win32api.keybd_event(
                code,
                win32api.MapVirtualKey(code, 0),
                flags | win32con.KEYEVENTF_KEYUP,
                0,
            )


@tool(risk=lambda arguments: label_risk(arguments["target"]))
def click_screen(
    x: int,
    y: int,
    target: Annotated[str, Field(description="The visible label of what is clicked")],
    button: Literal["left", "right", "middle"] = "left",
    clicks: Annotated[int, Field(ge=1, le=3)] = 1,
) -> str:
    """Click a screen position. Prefer click_element when the control is listed."""
    native.require_other_window_at(x, y)
    click_at(x, y, button, clicks)
    return f"Clicked {target} at {x}, {y}"


def click_at(x: int, y: int, button: str, clicks: int) -> None:
    native.step_aside(x, y)
    win32api.SetCursorPos((x, y))
    time.sleep(0.05)
    down, up = BUTTONS[button]
    for _ in range(clicks):
        win32api.mouse_event(down, 0, 0, 0, 0)
        win32api.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.05)


@tool(risk=Risk.CHANGE)
def drag_mouse(from_x: int, from_y: int, to_x: int, to_y: int) -> str:
    """Drag with the left mouse button from one screen position to another."""
    native.require_other_window_at(from_x, from_y)
    win32api.SetCursorPos((from_x, from_y))
    time.sleep(0.05)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    try:
        for step in range(1, 21):
            win32api.SetCursorPos(
                (
                    from_x + (to_x - from_x) * step // 20,
                    from_y + (to_y - from_y) * step // 20,
                )
            )
            time.sleep(0.015)
    finally:
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    return "Dragged"


@tool()
def scroll(
    x: int,
    y: int,
    notches: Annotated[int, Field(ge=-50, le=50, description="Positive scrolls up")],
) -> str:
    """Scroll the mouse wheel over a screen position."""
    native.step_aside(x, y)
    win32api.SetCursorPos((x, y))
    turn_wheel(notches)
    return "Scrolled"


def turn_wheel(notches: int) -> None:
    direction = 1 if notches > 0 else -1
    for _ in range(abs(notches)):
        win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, 120 * direction, 0)
        time.sleep(0.01)
