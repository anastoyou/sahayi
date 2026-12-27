"""Start apps, open files and links, manage processes and run commands."""

from __future__ import annotations

import difflib
import os
import re
import subprocess
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

import psutil
from pydantic import Field

from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError, tool

MAX_SLEEP = 20
LONG_SLEEP = re.compile(r"\b(?:Start-Sleep|sleep)\s+(?:-s\w*\s+)?(\d+)", re.IGNORECASE)
DOCUMENT_TYPES = set(
    ".txt .md .pdf .csv .json .log .doc .docx .xls .xlsx .ppt .pptx .odt .ods "
    ".png .jpg .jpeg .gif .bmp .webp .mp3 .wav .flac .m4a .mp4 .mkv .avi .mov "
    ".zip".split()
)


def _installed_apps() -> dict[str, str]:
    import win32com.client

    folder = win32com.client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder")
    return {item.Name: item.Path for item in folder.Items()}


def _expand(target: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(target)))


def _open_risk(arguments: dict[str, Any]) -> Risk:
    target = arguments["target"]
    if urlparse(target).scheme.lower() in ("http", "https"):
        return Risk.CHANGE
    path = _expand(target)
    if path.is_dir() or path.suffix.lower() in DOCUMENT_TYPES:
        return Risk.CHANGE
    return Risk.SENSITIVE  # Programs, scripts, shortcuts and other link types


@tool()
def list_apps(search: str = "") -> list[str]:
    """List installed apps, optionally only those whose name contains some text."""
    return sorted(
        name for name in _installed_apps() if search.casefold() in name.casefold()
    )


@tool(risk=Risk.CHANGE)
def open_app(name: str) -> str:
    """Start an installed app by its name in English, such as Notepad."""
    apps = _installed_apps()
    names = {item.casefold(): item for item in apps}
    wanted = name.casefold().strip()
    match = names.get(wanted)
    if match is None:
        partial = [original for key, original in names.items() if wanted in key]
        if len(partial) == 1:
            match = partial[0]
        else:
            close = difflib.get_close_matches(wanted, names, n=5)
            options = partial[:10] or [names[key] for key in close]
            raise ToolError(f"No single app matches {name!r}. Similar apps: {options}")
    os.startfile("shell:AppsFolder\\" + apps[match])
    return f"Started {match}. Its window may take a moment to appear."


@tool(risk=_open_risk)
def open_target(
    target: Annotated[str, Field(description="A web address, file or folder path")],
) -> str:
    """Open a web page, file or folder in its default app."""
    if urlparse(target).scheme.lower() in ("http", "https"):
        os.startfile(target)
    else:
        path = _expand(target)
        is_link = "://" in target or target.lower().startswith("ms-")
        if not is_link and not path.exists():
            raise ToolError(f"Not found: {path}")
        os.startfile(target if is_link else str(path))
    return f"Opened {target}"


@tool()
def list_processes(search: str = "") -> list[dict[str, Any]]:
    """List running processes, largest memory use first (up to 50)."""
    rows = []
    for process in psutil.process_iter(["pid", "name", "memory_info"]):
        name = process.info["name"] or ""
        memory = process.info["memory_info"]
        if search.casefold() in name.casefold():
            rows.append(
                {
                    "pid": process.info["pid"],
                    "name": name,
                    "memory_mb": round(memory.rss / 1024**2) if memory else 0,
                }
            )
    return sorted(rows, key=lambda row: -row["memory_mb"])[:50]


@tool(risk=Risk.SENSITIVE)
def end_process(pid: int) -> str:
    """Force a process to end. Unsaved work in it is lost."""
    if pid in (0, 4, os.getpid()):
        raise ToolError("That process cannot be ended.")
    try:
        process = psutil.Process(pid)
        name = process.name()
        process.terminate()
        process.wait(5)
    except psutil.Error as exc:
        raise ToolError(f"Could not end process {pid}: {exc}") from exc
    return f"Ended {name}"


def powershell(command: str, timeout: float) -> dict[str, Any]:
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"The command was stopped after {timeout:g} seconds.") from exc
    return {
        "exit_code": done.returncode,
        "output": done.stdout[-10000:],
        "errors": done.stderr[-4000:],
    }


@tool(risk=Risk.SENSITIVE, timeout=130)
def run_powershell(command: str) -> dict[str, Any]:
    """Run a PowerShell command, for tasks that no other tool covers.

    To wait, use wait_until: sleeping over 20 seconds here is refused.
    """
    if any(int(seconds) > MAX_SLEEP for seconds in LONG_SLEEP.findall(command)):
        raise ToolError("Nothing was run. Use wait_until to wait this long.")
    return powershell(command, 120)
