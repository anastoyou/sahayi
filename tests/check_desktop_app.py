"""Check that the running desktop app closes completely.

Start Sahayi, then run: python -m tests.check_desktop_app [--second-start]
With --second-start, it also checks that a second copy refuses to open.
"""

import subprocess
import sys
import time

import psutil
import win32con
import win32gui
import win32process

TITLE = "Sahayi"
APP_CLASS = "WindowsForms10."
MESSAGE_CLASS = "#32770"


def find_window(class_prefix, seconds=30):
    """Match the class as well as the title, because other windows share the title."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        handles = []
        win32gui.EnumWindows(lambda handle, _: handles.append(handle) or True, None)
        for handle in handles:
            if (
                win32gui.IsWindowVisible(handle)
                and win32gui.GetWindowText(handle) == TITLE
                and win32gui.GetClassName(handle).startswith(class_prefix)
            ):
                return handle
        time.sleep(0.2)
    sys.exit(f"FAILED: no {TITLE} window of class {class_prefix} appeared")


def check_second_start():
    second = subprocess.Popen([sys.executable, "-m", "sahayi"])
    message = find_window(MESSAGE_CLASS)
    win32gui.PostMessage(message, win32con.WM_CLOSE, 0, 0)
    second.wait(15)
    print("Second start: showed the message and exited")


def main():
    window = find_window(APP_CLASS)
    process = psutil.Process(win32process.GetWindowThreadProcessId(window)[1])
    print("App window", window, "process", process.pid, process.name())
    if "--second-start" in sys.argv:
        check_second_start()
    time.sleep(3)  # Let the page finish loading, as it would in normal use
    started = time.monotonic()
    win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
    try:
        process.wait(20)
    except psutil.TimeoutExpired:
        sys.exit("FAILED: the process is still running 20 seconds after closing")
    print(f"Closed: the process ended after {time.monotonic() - started:.1f} seconds")


if __name__ == "__main__":
    main()