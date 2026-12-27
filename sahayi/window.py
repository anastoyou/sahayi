"""The app window: normal size, a small flyout above every other app, or hidden.

Closing the window keeps Sahayi running behind its icon near the clock."""

from __future__ import annotations

import ctypes
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import win32api
import win32con
import win32gui

log = logging.getLogger(__name__)

FLYOUT_SIZE = (360, 84)  # At 100% display scaling
MARGIN = 16
MAX_DRAG_SECONDS = 60
CORNER_PREFERENCE, ROUND, DEFAULT = 33, 2, 0
SHOWN_IN_CAPTURES, HIDDEN_IN_CAPTURES = 0x00, 0x11
SM_SHUTTINGDOWN = 0x2000
ICON = Path(__file__).with_name("web") / "icon.ico"
ON_TOP_TRIES = 5
KEEP_PLACE = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE


class NoWindow:
    """Used when the interface runs without the desktop app, as in the tests."""

    can_float = False
    can_pin = False

    def attention(self, needed: bool) -> None:
        pass

    def pin(self, on: bool) -> None:
        pass

    def working(self, on: bool) -> None:
        pass

    def set_flyout(self, on: bool) -> None:
        pass

    def quit(self) -> None:
        pass

    def drag(self) -> None:
        pass


class AppWindow(NoWindow):
    """Callable from any thread except the window's own."""

    can_float = True
    can_pin = True

    def __init__(self) -> None:
        self.window: Any = None  # The pywebview window, once it exists
        self.flyout = False
        self._attention = False
        self._pinned = False
        self._working = False
        self._made_room = False  # For the assistant, until its task ends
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
        window.events.shown += self._shown

    def _shown(self) -> None:
        self._run(self._add_tray)
        self._update()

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

    def _update(self) -> None:
        """Go above other windows or back among them."""
        if self.window is None or self.window.native is None:
            return
        pinned = self._pinned and not self._made_room
        # The assistant's screenshots show what is under a window it cannot cover.
        hidden = self.flyout or (pinned and self._working)
        ctypes.windll.user32.SetWindowDisplayAffinity(
            self._handle, HIDDEN_IN_CAPTURES if hidden else SHOWN_IN_CAPTURES
        )
        self._keep_on_top(self.flyout or self._attention or pinned)

    def _keep_on_top(self, on: bool) -> None:
        handle = self._handle
        if not on:
            win32gui.SetWindowPos(handle, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, KEEP_PLACE)
            return
        for _ in range(ON_TOP_TRIES):
            win32gui.SetWindowPos(handle, win32con.HWND_TOPMOST, 0, 0, 0, 0, KEEP_PLACE)
            if self._is_above_others():
                return
            # While the user works in another program, Windows can report success without
            # doing it. Asking again only helps after asking for the opposite.
            win32gui.SetWindowPos(handle, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, KEEP_PLACE)
        win32gui.SetWindowPos(handle, win32con.HWND_TOPMOST, 0, 0, 0, 0, KEEP_PLACE)
        log.warning("Windows may not have put the window above the others")

    def _is_above_others(self) -> bool:
        """Look at the real order, because the topmost style can be set without effect."""
        user32 = ctypes.windll.user32
        order: list[int] = []
        win32gui.EnumWindows(lambda handle, _: order.append(handle), None)
        for handle in order:  # From front to back
            topmost = user32.GetWindowLongW(handle, win32con.GWL_EXSTYLE)
            if handle == self._handle:
                return bool(topmost & win32con.WS_EX_TOPMOST)
            if user32.IsWindowVisible(handle) and not topmost & win32con.WS_EX_TOPMOST:
                return False
        return False

    def pin(self, on: bool) -> None:
        """Keep the window above others, because the user wants it there."""
        self._pinned = on
        self._update()

    def working(self, on: bool) -> None:
        """Told when a task starts and ends."""
        self._working = on
        self._made_room = False
        self._update()

    def attention(self, needed: bool) -> None:
        """Stay above other windows while a question waits, without taking focus."""
        self._attention = needed
        if self.window is None or self.window.native is None:
            return
        if needed and not win32gui.IsWindowVisible(self._handle):
            self._run(self.window.native.Show)
        if needed and win32gui.IsIconic(self._handle):
            win32gui.ShowWindow(self._handle, win32con.SW_SHOWNOACTIVATE)
        self._update()

    def set_flyout(self, on: bool) -> None:
        if on == self.flyout:
            return
        self._run(self._shrink if on else self._expand)
        self.flyout = on
        self._update()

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
        self._round_corners(ROUND)

    def _expand(self) -> None:
        self._position = win32gui.GetWindowRect(self._handle)[:2]
        self._round_corners(DEFAULT)
        for name in ("FormBorderStyle", "MinimumSize", "Bounds", "WindowState"):
            setattr(self.window.native, name, self._normal[name])

    def _round_corners(self, corners: int) -> None:
        value = ctypes.c_int(corners)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            self._handle, CORNER_PREFERENCE, ctypes.byref(value), ctypes.sizeof(value)
        )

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
        """Uncover a point the assistant wants to click."""
        if not (self.flyout or (self._pinned and self._working)):
            return
        left, top, right, bottom = win32gui.GetWindowRect(self._handle)
        if not (left <= x < right and top <= y < bottom):
            return
        if self.flyout:  # Change to the other half of the screen
            area = self._work_area((x, y))
            in_lower_half = (top + bottom) / 2 > (area[1] + area[3]) / 2
            self._place(left, area[1] if in_lower_half else area[3] - 1)
        else:
            self._made_room = True
            self._update()
            win32gui.SetWindowPos(
                self._handle, win32con.HWND_BOTTOM, 0, 0, 0, 0, KEEP_PLACE
            )
