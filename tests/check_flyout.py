"""Check hands-free mode in the real app window, with scripted replies and no microphone.

Run: python -m tests.check_flyout [--mouse] [folder for pictures]
With --mouse it also moves the real mouse, so do not touch the mouse meanwhile.
A Sahayi window appears for some seconds. Nothing is recorded, and settings and chats go
to a temporary folder.
"""

import os
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

os.environ["SAHAYI_DATA_DIR"] = tempfile.mkdtemp()

import mss
import mss.tools
import webview
import win32api
import win32con
import win32gui

from sahayi import server as server_module
from sahayi import window as window_module
from sahayi.core import native
from sahayi.core.config import Settings
from sahayi.server import LocalServer, Service
from sahayi.window import AppWindow
from tests.try_interface import StandIn

problems = []


class SilentRecorder:
    finished = heard_speech = False

    def start(self):
        pass

    def stop(self):
        return b""


def check(name, passed):
    print("ok    " if passed else "FAILED", name)
    if not passed:
        problems.append(name)


def picture(handle, name):
    folders = [item for item in sys.argv[1:] if item != "--mouse"]
    if folders:
        left, top, right, bottom = win32gui.GetWindowRect(handle)
        with mss.MSS() as capture:
            shot = capture.grab((left, top, right, bottom))
        mss.tools.to_png(shot.rgb, shot.size, output=str(Path(folders[0]) / name))


def mouse(*steps):
    """Real mouse input: positions to move to, and "down" or "up"."""
    for step in steps:
        if step == "down":
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        elif step == "up":
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        else:
            win32api.SetCursorPos(step)
        time.sleep(0.05)


def is_on_top(handle):
    return bool(win32gui.GetWindowLong(handle, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOPMOST)


def scenario(app, page):
    def script(code):
        return page.evaluate_js(code)

    def wait(code, seconds=10):
        deadline = time.monotonic() + seconds
        while not script(code) and time.monotonic() < deadline:
            time.sleep(0.1)
        return bool(script(code))

    try:
        check("page loaded", wait("!!document.querySelector('.welcome')", 20))
        handle = app._handle
        normal = win32gui.GetWindowRect(handle)
        script("document.getElementById('hands-free').click()")
        check("hands-free listens", wait("document.getElementById('orb').className === 'listening'"))
        time.sleep(0.5)
        left, top, right, bottom = small = win32gui.GetWindowRect(handle)
        check("small", right - left < (normal[2] - normal[0]) / 2 and bottom - top < 200)
        check("above other windows", is_on_top(handle))
        style = win32gui.GetWindowLong(handle, win32con.GWL_STYLE)
        check("no title bar", style & win32con.WS_CAPTION != win32con.WS_CAPTION)
        check("fills the flyout", script("innerWidth") < 420 and script("innerHeight") < 120)
        picture(handle, "flyout.png")

        native.step_aside(left + 5, top + 5)
        moved = win32gui.GetWindowRect(handle)
        check("steps aside for a click", moved != small and moved[2] - moved[0] == right - left)

        app.attention(True)
        app.attention(False)
        check("still above after a question", is_on_top(handle))

        if "--mouse" in sys.argv:
            cursor = win32api.GetCursorPos()
            x, y = moved[0] + 120, moved[1] + 40
            path = [(x - step, y + step) for step in range(0, 101, 5)]
            mouse(path[0], "down", *path[1:])
            time.sleep(0.3)
            disturbed = win32api.GetCursorPos() != path[-1]
            mouse("up")
            time.sleep(0.2)
            dragged = win32gui.GetWindowRect(handle)
            far = dragged[0] - moved[0], dragged[1] - moved[1]
            if disturbed:
                print("note   the mouse was moved by someone else, so run this again")
            check(f"follows the mouse {far}", far[0] < -60 and far[1] > 60)
            check("dragging keeps it small", dragged[2] - dragged[0] == right - left)
            moved = dragged

            mouse((moved[0] + 120, moved[1] + 40), "down", "up", "down", "up", cursor)
        else:
            double = "new MouseEvent('dblclick', {bubbles: true})"
            script(f"document.getElementById('flyout-words').dispatchEvent({double})")
        check("double-click restores", wait("!document.body.classList.contains('mini')"))
        time.sleep(0.5)
        check("same place and size", win32gui.GetWindowRect(handle) == normal)
        check("no longer above", not is_on_top(handle))
        picture(handle, "normal.png")

        script("document.getElementById('to-flyout').click()")
        check("mini window button", wait("document.body.classList.contains('mini')"))
        time.sleep(0.5)
        check("remembers its place", win32gui.GetWindowRect(handle) == moved)
        for monitor, _, _ in win32api.EnumDisplayMonitors():
            area = win32api.GetMonitorInfo(monitor)["Work"]
            app._place(area[0] + 200, area[1] + 200)
            there = win32gui.GetWindowRect(handle)
            app.set_flyout(False)
            restored = win32gui.GetWindowRect(handle) == normal
            app.set_flyout(True)
            again = win32gui.GetWindowRect(handle)
            check(f"monitor {area}: {there}", there[:2] == (area[0] + 200, area[1] + 200))
            check("comes back to that monitor", restored and again == there)
        script("listen('cancel')")
        wait("recording === 'off'")
        script("api('POST', 'chat', {text: 'permission', conversation: null})")
        check("a question opens the full window", wait("!!document.querySelector('.approval')"))
        wait("!document.body.classList.contains('mini')")
        check("full window above others", is_on_top(handle))
        script("document.querySelector('.approval button').click()")
        check("then returns to the flyout", wait("document.body.classList.contains('mini')"))
        check("shows the reply", wait("document.getElementById('flyout-text').textContent.length > 5"))
        picture(handle, "flyout-reply.png")
    except Exception as exc:
        check(f"no error: {type(exc).__name__}: {exc}", False)
    finally:
        page.destroy()


def main():
    # Otherwise the flyout would be missing from the pictures.
    window_module.HIDDEN_IN_CAPTURES = window_module.SHOWN_IN_CAPTURES
    server_module.Recorder = SilentRecorder
    ai = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    threading.Thread(target=ai.serve_forever, daemon=True).start()
    Settings(
        provider="custom",
        model="stand-in",
        permission_mode="ask_sensitive",
        speak_replies=False,
        base_url=f"http://127.0.0.1:{ai.server_port}/v1/",
    ).save()
    app = AppWindow()
    native.step_aside = app.step_aside
    server = LocalServer(Service(app))
    server.start()
    app.window = webview.create_window(
        "Sahayi check", server.url, width=1080, height=760, min_size=(420, 520)
    )
    webview.start(scenario, (app, app.window))
    server.close()
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
