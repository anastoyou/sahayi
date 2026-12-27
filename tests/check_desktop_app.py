"""Check hiding, showing again and quitting with the real app.

Run: python -m tests.check_desktop_app
It uses a temporary data folder, so a Sahayi that is already open is not affected.
"""

import ctypes
import os
import subprocess
import sys
import tempfile
import time

import psutil
import win32con
import win32gui
import win32process

TITLE = "Sahayi"
APP_CLASS = "WindowsForms10."


def find_window(pids, visible=True, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        handles = []
        win32gui.EnumWindows(lambda handle, _: handles.append(handle) or True, None)
        for handle in handles:
            if (
                win32gui.GetWindowText(handle) == TITLE
                and win32gui.GetClassName(handle).startswith(APP_CLASS)
                and win32process.GetWindowThreadProcessId(handle)[1] in pids()
                and bool(win32gui.IsWindowVisible(handle)) == visible
            ):
                return handle
        time.sleep(0.2)
    sys.exit(f"FAILED: no {'visible' if visible else 'hidden'} {TITLE} window")


def main():
    env = {**os.environ, "SAHAYI_DATA_DIR": tempfile.mkdtemp()}
    command = [sys.executable, "-m", "sahayi"]
    app = psutil.Popen(command, env=env)

    def pids():
        return {app.pid, *(child.pid for child in app.children(recursive=True))}

    try:
        window = find_window(pids)
        time.sleep(4)  # Let the page finish loading, as it would in normal use
        win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
        find_window(pids, visible=False)
        time.sleep(1)
        assert app.is_running() and not win32gui.IsWindowVisible(window)
        print("ok     closing hides the window and keeps the app running")

        subprocess.run(command, env=env, timeout=20, check=True)
        find_window(pids)
        print("ok     starting it again shows the window")

        programs = [p for p in app.children(recursive=True) if "cloudflared" in p.name()]
        print("       tunnel programs running:", len(programs))
        started = time.monotonic()
        subprocess.run([*command, "--quit"], env=env, timeout=20, check=True)
        app.wait(20)
        print(f"ok     --quit ended the app after {time.monotonic() - started:.1f} seconds")
        gone, left = psutil.wait_procs(programs, timeout=5)
        print("FAILED the tunnel is still running" if left else "ok     the tunnel ended too")
    finally:
        for process in [*app.children(recursive=True), app] if app.is_running() else []:
            process.kill()


if __name__ == "__main__":
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    main()
