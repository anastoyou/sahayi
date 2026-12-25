"""See the screen, and click positions on what was seen."""

from __future__ import annotations

import io
from typing import Annotated, Any, Literal

import mss
import win32gui
from PIL import Image
from pydantic import Field

from sahayi.core import native
from sahayi.core.registry import ToolError, ToolResult, tool

from .input import click_screen, label_risk

MAX_IMAGE_SIDE = 1600
Position = Annotated[int, Field(ge=0, le=1000)]
_last_area: dict[str, int] | None = None


def _window_area(window: int, desktop: dict[str, int]) -> dict[str, int]:
    native.require_window(window)
    if win32gui.IsIconic(window):
        raise ToolError("That window is minimized. Call focus_window first.")
    left, top, right, bottom = win32gui.GetWindowRect(window)
    left = max(left, desktop["left"])
    top = max(top, desktop["top"])
    right = min(right, desktop["left"] + desktop["width"])
    bottom = min(bottom, desktop["top"] + desktop["height"])
    if right <= left or bottom <= top:
        raise ToolError("That window is outside the visible screen.")
    return {"left": left, "top": top, "width": right - left, "height": bottom - top}


@tool()
def look_at_screen(
    window: Annotated[
        int, Field(description="Window to capture, or 0 for the main screen")
    ] = 0,
) -> ToolResult:
    """Take a screenshot to see what is visible.

    A window covered by another one is captured as it appears on the screen, so
    call focus_window first. Use click_screenshot to click something in the image.
    """
    global _last_area
    with mss.MSS() as capture:
        if window:
            area = _window_area(window, capture.monitors[0])
        else:
            main = capture.monitors[1]
            area = {key: main[key] for key in ("left", "top", "width", "height")}
        shot = capture.grab(area)
    image = Image.frombytes("RGB", shot.size, shot.rgb)
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    _last_area = area
    return ToolResult(True, {"screen_area": area}, buffer.getvalue())


def _click_risk(arguments: dict[str, Any]) -> Any:
    return label_risk(arguments["target"])


@tool(risk=_click_risk)
def click_screenshot(
    x: Annotated[Position, Field(description="0 is the left edge, 1000 the right")],
    y: Annotated[Position, Field(description="0 is the top edge, 1000 the bottom")],
    target: Annotated[str, Field(description="The visible label of what is clicked")],
    button: Literal["left", "right", "middle"] = "left",
    clicks: Annotated[int, Field(ge=1, le=3)] = 1,
) -> str:
    """Click a position in the latest screenshot, on a scale of 0 to 1000.

    Prefer click_element when inspect_window lists the control.
    """
    if _last_area is None:
        raise ToolError("Call look_at_screen first.")
    screen_x = _last_area["left"] + x * (_last_area["width"] - 1) // 1000
    screen_y = _last_area["top"] + y * (_last_area["height"] - 1) // 1000
    return click_screen(screen_x, screen_y, target, button, clicks)