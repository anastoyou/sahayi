"""Start the desktop app: python -m sahayi"""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import threading
from ctypes import wintypes
from logging.handlers import RotatingFileHandler

import win32api
import win32con
import win32event
import win32gui
import winerror

from .core.config import data_dir
from .core.native import window_process_id
from .server import LocalServer, Service

TITLE = "Sahayi"
log = logging.getLogger(__name__)


def set_attention(needed: bool) -> None:
    """Show the window above others while a question waits, without taking focus."""
    handles: list[int] = []
    win32gui.EnumWindows(lambda handle, _: handles.append(handle) or True, None)
    for handle in handles:
        if win32gui.GetWindowText(handle) != TITLE:
            continue
        if window_process_id(handle) != os.getpid():
            continue
        if needed and win32gui.IsIconic(handle):
            win32gui.ShowWindow(handle, win32con.SW_SHOWNOACTIVATE)
        win32gui.SetWindowPos(
            handle,
            win32con.HWND_TOPMOST if needed else win32con.HWND_NOTOPMOST,
            0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )


def watch_stop_hotkey(server: LocalServer) -> None:
    """Ctrl+Alt+Q stops the current task from anywhere in Windows."""
    user32 = ctypes.WinDLL("user32")
    if not user32.RegisterHotKey(
        None, 1, win32con.MOD_CONTROL | win32con.MOD_ALT, ord("Q")
    ):
        log.warning("Ctrl+Alt+Q is already used by another app")
        return
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        if message.message == win32con.WM_HOTKEY:
            server.stop_task()


def main() -> None:
    parser = argparse.ArgumentParser(prog="sahayi")
    parser.add_argument("--debug", action="store_true", help="show developer tools")
    options = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            RotatingFileHandler(
                data_dir() / "sahayi.log",
                maxBytes=1_000_000,
                backupCount=2,
                encoding="utf-8",
            )
        ],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # At INFO level this logger writes connection addresses, which contain the token.
    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)

    lock = win32event.CreateMutex(None, False, "Local\\SahayiAssistant")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        win32api.MessageBox(0, "Sahayi is already running.", TITLE)
        return

    import webview

    server = LocalServer(Service(set_attention))
    server.start()
    threading.Thread(target=watch_stop_hotkey, args=(server,), daemon=True).start()
    try:
        webview.create_window(
            TITLE, server.url, width=1080, height=760, min_size=(420, 520)
        )
        webview.start(debug=options.debug)
    finally:
        server.close()
        win32api.CloseHandle(lock)


if __name__ == "__main__":
    main()