"""System information and Windows settings."""

from __future__ import annotations

import ctypes
import platform
import subprocess
import winreg
from datetime import datetime
from typing import Annotated, Any, Literal

import psutil
import win32clipboard
import win32con
import win32gui
from pydantic import Field

from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError, tool

Percent = Annotated[int, Field(ge=0, le=100)]
THEME_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
SETTINGS_PAGES = {
    "home": "", "display": "display", "sound": "sound", "wifi": "network-wifi",
    "bluetooth": "bluetooth", "network": "network", "apps": "appsfeatures",
    "updates": "windowsupdate", "battery": "batterysaver", "storage": "storagesense",
    "language": "regionlanguage", "privacy": "privacy",
    "notifications": "notifications", "personalization": "personalization",
    "microphone": "privacy-microphone", "accounts": "yourinfo",
}


def _speakers() -> Any:
    from pycaw.pycaw import AudioUtilities

    device = AudioUtilities.GetSpeakers()
    if device is None:
        raise ToolError("No speakers were found.")
    return device.EndpointVolume


@tool()
def system_info() -> dict[str, Any]:
    """Get the date and time, Windows version, processor, memory, disks and battery."""
    memory = psutil.virtual_memory()
    battery = psutil.sensors_battery()
    disks = []
    for part in psutil.disk_partitions():
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append(
            {
                "drive": part.mountpoint,
                "free_gb": round(usage.free / 1024**3, 1),
                "total_gb": round(usage.total / 1024**3, 1),
            }
        )
    return {
        "now": datetime.now().astimezone().isoformat(timespec="seconds"),
        "windows": platform.platform(),
        "computer": platform.node(),
        "cpu_percent": psutil.cpu_percent(0.3),
        "logical_processors": psutil.cpu_count(),
        "memory_used_percent": memory.percent,
        "memory_total_gb": round(memory.total / 1024**3, 1),
        "disks": disks,
        "battery": battery
        and {"percent": battery.percent, "charging": battery.power_plugged},
        "started": datetime.fromtimestamp(psutil.boot_time()).isoformat(
            timespec="minutes"
        ),
    }


@tool()
def get_volume() -> dict[str, Any]:
    """Get the speaker volume."""
    speakers = _speakers()
    return {
        "percent": round(speakers.GetMasterVolumeLevelScalar() * 100),
        "muted": bool(speakers.GetMute()),
    }


@tool(risk=Risk.CHANGE)
def set_volume(percent: Percent, muted: bool = False) -> str:
    """Set the speaker volume."""
    speakers = _speakers()
    speakers.SetMasterVolumeLevelScalar(percent / 100, None)
    speakers.SetMute(int(muted), None)
    return f"Volume {percent}%" + (", muted" if muted else "")


@tool(risk=Risk.CHANGE)
def set_brightness(percent: Percent) -> str:
    """Set the screen brightness."""
    import screen_brightness_control

    try:
        screen_brightness_control.set_brightness(percent)
    except Exception as exc:
        raise ToolError(f"This display does not allow it: {exc}") from exc
    return f"Brightness {percent}%"


@tool(risk=Risk.CHANGE)
def set_theme(theme: Literal["light", "dark"]) -> str:
    """Switch Windows and apps between light and dark mode."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, THEME_KEY) as key:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(theme == "light"))
    win32gui.SendMessageTimeout(
        win32con.HWND_BROADCAST,
        win32con.WM_SETTINGCHANGE,
        0,
        "ImmersiveColorSet",
        win32con.SMTO_ABORTIFHUNG,
        1000,
    )
    return f"Theme set to {theme}"


@tool(risk=Risk.CHANGE)
def open_settings(
    page: Annotated[str, Field(description="One of: " + ", ".join(SETTINGS_PAGES))],
) -> str:
    """Open a page of the Windows Settings app."""
    import os

    if page not in SETTINGS_PAGES:
        raise ToolError(f"Unknown page. Choose one of: {list(SETTINGS_PAGES)}")
    os.startfile("ms-settings:" + SETTINGS_PAGES[page])
    return f"Opened {page} settings"


@tool(risk=Risk.SENSITIVE)
def read_clipboard() -> str:
    """Read text from the clipboard, which may contain private information."""
    win32clipboard.OpenClipboard()
    try:
        if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return ""
        return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()


@tool(risk=Risk.CHANGE)
def write_clipboard(text: str) -> str:
    """Put text on the clipboard."""
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
    finally:
        win32clipboard.CloseClipboard()
    return "Copied"


@tool()
def list_services(search: str = "") -> list[dict[str, str]]:
    """List Windows services and whether they are running."""
    import win32service

    manager = win32service.OpenSCManager(
        None, None, win32service.SC_MANAGER_ENUMERATE_SERVICE
    )
    try:
        services = win32service.EnumServicesStatus(manager)
    finally:
        win32service.CloseServiceHandle(manager)
    return [
        {
            "name": name,
            "title": title,
            "state": "running"
            if status[1] == win32service.SERVICE_RUNNING
            else "not running",
        }
        for name, title, status in services
        if search.casefold() in f"{name} {title}".casefold()
    ]


@tool(risk=Risk.SENSITIVE)
def power_action(action: Literal["lock", "sleep", "restart", "shut_down"]) -> str:
    """Lock the PC, put it to sleep, restart it or shut it down."""
    if action == "lock":
        if not ctypes.windll.user32.LockWorkStation():
            raise ToolError("Windows could not lock the PC.")
    elif action == "sleep":
        if not ctypes.windll.powrprof.SetSuspendState(0, 0, 0):
            raise ToolError("Windows could not go to sleep.")
    else:
        flag = "/r" if action == "restart" else "/s"
        done = subprocess.run(
            ["shutdown", flag, "/t", "10"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if done.returncode:
            raise ToolError(done.stderr.strip() or "Windows refused the request.")
        return "Starting in 10 seconds. Running 'shutdown /a' cancels it."
    return "Done"