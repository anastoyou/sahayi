"""The app window: normal size, a small flyout above every other app, or hidden.

Closing the window keeps Sahayi running behind its icon near the clock."""

from __future__ import annotations

import ctypes
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import win32api
import win32con
import win32gui

FLYOUT_SIZE = (360, 84)  # At 100% display scaling
MARGIN = 16
MAX_DRAG_SECONDS = 60
CORNER_PREFERENCE, ROUND, DEFAULT = 33, 2, 0
SHOWN_IN_CAPTURES, HIDDEN_IN_CAPTURES = 0x00, 0x11
SM_SHUTTINGDOWN = 0x2000
ICON = Path(__file__).with_name("web") / "icon.ico"
KEEP_PLACE = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE


class NoWindow:
    """Used when the interface runs without the desktop app, as in the tests."""

    can_float = False

    def attention(self, needed: bool) -> None:
        pass

    def set_flyout(self, on: bool) -> None:
        pass

    def drag(self) -> None:
        pass


class AppWindow(NoWindow):
    """Callable from any thread except the window's own."""

    can_float = True

    def __init__(self) -> None:
        self.window: Any = None  # The pywebview window, once it exists
        self.flyout = False
        self._attention = False
        self._normal: dict[str, Any] = {}
        self._position: tuple[int, int] | None = None
        self.send: Callable[[dict[str, Any]], None] = lambda event: None
        self._tray: Any = None
        self._quitting = False
        self._explained = False

    def attach(self, window: Any) -> None:
        """Take over a pywebview window that is about to be shown."""
        self.window = window
        window.events.closing += self._closing
        window.events.shown += lambda: self._run(self._add_tray)

    # Icon near the clock

    def _add_tray(self) -> None:
        from System.Drawing import Icon
        from System.Windows.Forms import ContextMenuStrip, MouseButtons, NotifyIcon

        menu = ContextMenuStrip()
        for label, action in (
            ("Open Sahayi", self._show),
            ("Connect phone", self._show_phone),
            ("Quit", self._quit),
        ):
            item = menu.Items.Add(label)
            item.Click += lambda sender, args, action=action: action()
        self._tray = tray = NotifyIcon()
        tray.Icon = Icon(str(ICON))
        tray.Text = "Sahayi"
        tray.ContextMenuStrip = menu
        tray.MouseClick += lambda sender, args: (
            self._show() if args.Button == MouseButtons.Left else None
        )
        tray.Visible = True

    def _closing(self) -> bool | None:
        """Hide instead of closing, except when quitting or when Windows shuts down."""
        if self._quitting or win32api.GetSystemMetrics(SM_SHUTTINGDOWN) or not self._tray:
            if self._tray:
                self._tray.Visible = False
            return None
        from System.Windows.Forms import ToolTipIcon

        self.window.native.Hide()
        self.send({"type": "hidden"})
        if not self._explained:
            self._explained = True
            self._tray.ShowBalloonTip(
                5000, "Sahayi is still running",
                "Open it, or quit it, from this icon near the clock.", ToolTipIcon.Info,
            )
        return False

    def _show(self) -> None:
        from System.Windows.Forms import FormWindowState

        form = self.window.native
        form.Show()
        if form.WindowState == FormWindowState.Minimized:
            form.WindowState = FormWindowState.Normal
        form.Activate()
        ctypes.windll.user32.SetForegroundWindow(self._handle)

    def _show_phone(self) -> None:
        self._show()
        self.send({"type": "show_phone"})

    def _quit(self) -> None:
        self._quitting = True
        self.window.native.Close()

    def show(self) -> None:
        self._run(self._show)

    def quit(self) -> None:
        self._run(self._quit)

    # Size and place

    @property
    def _handle(self) -> int:
        return self.window.native.Handle.ToInt32()

    def _run(self, work: Callable[[], None]) -> None:
        """Windows Forms may only be changed on the thread that owns the window."""
        from System import Action

        self.window.native.Invoke(Action(work))

    def _update_on_top(self) -> None:
        on_top = self.flyout or self._attention
        place = win32con.HWND_TOPMOST if on_top else win32con.HWND_NOTOPMOST
        win32gui.SetWindowPos(self._handle, place, 0, 0, 0, 0, KEEP_PLACE)

    def attention(self, needed: bool) -> None:
        """Stay above other windows while a question waits, without taking focus."""
        self._attention = needed
        if self.window is None or self.window.native is None:
            return
        if needed and not win32gui.IsWindowVisible(self._handle):
            self._run(self.window.native.Show)
        if needed and win32gui.IsIconic(self._handle):
            win32gui.ShowWindow(self._handle, win32con.SW_SHOWNOACTIVATE)
        self._update_on_top()

    def set_flyout(self, on: bool) -> None:
        if on == self.flyout:
            return
        self._run(self._shrink if on else self._expand)
        self.flyout = on
        self._update_on_top()

    def _shrink(self) -> None:
        from System.Drawing import Size
        from System.Windows.Forms import FormBorderStyle, FormWindowState

        form = self.window.native
        is_normal = form.WindowState == FormWindowState.Normal
        self._normal = {
            "MinimumSize": form.MinimumSize,
            "FormBorderStyle": form.FormBorderStyle,
            "Bounds": form.Bounds if is_normal else form.RestoreBounds,
            "WindowState": form.WindowState,
        }
        form.WindowState = FormWindowState.Normal
        form.MinimumSize = Size(0, 0)
        form.FormBorderStyle = getattr(FormBorderStyle, "None")
        if self._position is None:  # At first, bottom right
            area = self._work_area(win32gui.GetWindowRect(self._handle)[:2])
            self._position = area[2] - 1, area[3] - 1
        self._place(*self._position)
        self._decorate(ROUND, HIDDEN_IN_CAPTURES)

    def _expand(self) -> None:
        self._position = win32gui.GetWindowRect(self._handle)[:2]
        self._decorate(DEFAULT, SHOWN_IN_CAPTURES)
        for name in ("FormBorderStyle", "MinimumSize", "Bounds", "WindowState"):
            setattr(self.window.native, name, self._normal[name])

    def _decorate(self, corners: int, capture: int) -> None:
        value = ctypes.c_int(corners)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            self._handle, CORNER_PREFERENCE, ctypes.byref(value), ctypes.sizeof(value)
        )
        # The assistant's screenshots show what is under the flyout.
        ctypes.windll.user32.SetWindowDisplayAffinity(self._handle, capture)

    @staticmethod
    def _work_area(point: tuple[int, int]) -> tuple[int, int, int, int]:
        monitor = win32api.MonitorFromPoint(point, win32con.MONITOR_DEFAULTTONEAREST)
        return win32api.GetMonitorInfo(monitor)["Work"]

    def _place(self, left: int, top: int) -> None:
        """Put the flyout on the monitor at this point, fully visible."""
        area = self._work_area((left, top))
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER
        # The second round uses the scaling of the monitor it has arrived on.
        for _ in range(2):
            scale = ctypes.windll.user32.GetDpiForWindow(self._handle) / 96
            width, height = (round(side * scale) for side in FLYOUT_SIZE)
            x = max(area[0] + MARGIN, min(left, area[2] - width - MARGIN))
            y = max(area[1] + MARGIN, min(top, area[3] - height - MARGIN))
            win32gui.SetWindowPos(self._handle, 0, x, y, width, height, flags)

    def drag(self) -> None:
        """Move with the mouse until its button is released."""
        if not self.flyout:
            return
        swapped = win32api.GetSystemMetrics(win32con.SM_SWAPBUTTON)
        button = win32con.VK_RBUTTON if swapped else win32con.VK_LBUTTON
        left, top = win32gui.GetWindowRect(self._handle)[:2]
        start = win32api.GetCursorPos()
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_NOSIZE
        deadline = time.monotonic() + MAX_DRAG_SECONDS
        while win32api.GetAsyncKeyState(button) & 0x8000 and time.monotonic() < deadline:
            x, y = win32api.GetCursorPos()
            place = (left + x - start[0], top + y - start[1])
            win32gui.SetWindowPos(self._handle, 0, *place, 0, 0, flags)
            time.sleep(0.01)
        self._place(*win32gui.GetWindowRect(self._handle)[:2])

    def step_aside(self, x: int, y: int) -> None:
        """Uncover a point the assistant wants to click, by changing screen halves."""
        if not self.flyout:
            return
        left, top, right, bottom = win32gui.GetWindowRect(self._handle)
        if left <= x < right and top <= y < bottom:
            area = self._work_area((x, y))
            in_lower_half = (top + bottom) / 2 > (area[1] + area[3]) / 2
            self._place(left, area[1] if in_lower_half else area[3] - 1)
