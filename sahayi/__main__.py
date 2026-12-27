"""Start the desktop app: python -m sahayi"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import logging
import threading
from ctypes import wintypes
from logging.handlers import RotatingFileHandler

import pywintypes
import win32api
import win32con
import win32event
import winerror

from .core.config import data_dir
from .core import native
from .server import LocalServer, Service
from .window import ICON, AppWindow

TITLE = "Sahayi"
log = logging.getLogger(__name__)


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


def shared_name(kind: str) -> str:
    """A Windows object name for this user's data folder, so copies find each other."""
    folder = hashlib.sha256(str(data_dir()).casefold().encode()).hexdigest()[:16]
    return f"Local\\Sahayi{kind}-{folder}"


def signal_running_copy(kind: str) -> None:
    try:
        event = win32event.OpenEvent(
            win32event.EVENT_MODIFY_STATE, False, shared_name(kind)
        )
    except pywintypes.error:
        return  # It is still starting or already closing
    win32event.SetEvent(event)


def watch_signals(window: AppWindow) -> None:
    """Another start shows this window, and --quit closes the app."""
    events = [
        win32event.CreateEvent(None, False, False, shared_name(kind))
        for kind in ("Show", "Quit")
    ]
    while True:
        which = win32event.WaitForMultipleObjects(events, False, win32event.INFINITE)
        try:
            if which == win32event.WAIT_OBJECT_0:
                window.show()
            else:
                window.quit()
                return
        except Exception:
            log.exception("The window did not respond")


def main() -> None:
    parser = argparse.ArgumentParser(prog="sahayi")
    parser.add_argument("--debug", action="store_true", help="show developer tools")
    parser.add_argument("--quit", action="store_true", help="close the running app")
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

    lock = win32event.CreateMutex(None, False, shared_name("Running"))
    already_running = win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
    if already_running or options.quit:
        signal_running_copy("Quit" if options.quit else "Show")
        return

    import webview

    window = AppWindow()
    native.step_aside = window.step_aside
    server = LocalServer(Service(window), phone=True)
    window.send = server.send
    server.start()
    threading.Thread(target=watch_stop_hotkey, args=(server,), daemon=True).start()
    try:
        window.attach(
            webview.create_window(
                TITLE, server.url, width=1080, height=760, min_size=(420, 520)
            )
        )
        window.window.events.shown += lambda: threading.Thread(
            target=watch_signals, args=(window,), daemon=True
        ).start()
        webview.start(debug=options.debug, icon=str(ICON))
    finally:
        server.close()
        win32api.CloseHandle(lock)


if __name__ == "__main__":
    main()
