"""File and folder management."""

from __future__ import annotations

import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from send2trash import send2trash

from sahayi.core.config import data_dir
from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError, tool

PRIVATE_NAMES = {".ssh", ".aws", ".gnupg", ".env", "credentials", "login data"}
MAX_READ_BYTES = 200_000


def _path(value: str) -> Path:
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        raise ToolError("Use a full path. user_folders lists the common ones.")
    return path.resolve()


def _existing(value: str) -> Path:
    path = _path(value)
    if not path.exists():
        raise ToolError(f"Not found: {path}")
    return path


def _is_protected(path: Path) -> bool:
    """Places where a change could affect Windows, startup or this app's safety."""
    roots = [data_dir().resolve()]
    for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        if os.environ.get(name):
            roots.append(Path(os.environ[name]).resolve())
    if any(path.is_relative_to(root) for root in roots):
        return True
    return "startup" in (part.casefold() for part in path.parts)


def _read_risk(arguments: dict[str, Any]) -> Risk:
    parts = {part.casefold() for part in _path(arguments["path"]).parts}
    return Risk.SENSITIVE if parts & PRIVATE_NAMES else Risk.SAFE


def _write_risk(arguments: dict[str, Any]) -> Risk:
    path = _path(arguments["path"])
    return Risk.SENSITIVE if path.exists() or _is_protected(path) else Risk.CHANGE


def _transfer_risk(arguments: dict[str, Any]) -> Risk:
    paths = (_path(arguments["source"]), _path(arguments["destination"]))
    return Risk.SENSITIVE if any(map(_is_protected, paths)) else Risk.CHANGE


def _new_destination(source: Path, destination: str) -> Path:
    target = _path(destination)
    if target.is_dir():
        target = target / source.name
    if target.exists():
        raise ToolError(f"Already exists: {target}")
    if source.is_dir() and target.is_relative_to(source):
        raise ToolError("A folder cannot be placed inside itself.")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


@tool()
def user_folders() -> dict[str, str]:
    """Get the real paths of Desktop, Documents, Downloads and similar folders."""
    from win32com.shell import shell, shellcon

    result = {"Home": str(Path.home())}
    for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"):
        identifier = getattr(shellcon, f"FOLDERID_{name}")
        result[name] = shell.SHGetKnownFolderPath(identifier, 0, None)
    return result


@tool()
def list_folder(path: str) -> dict[str, Any]:
    """List the files and folders inside a folder (up to 500)."""
    folder = _existing(path)
    if not folder.is_dir():
        raise ToolError("That is a file, not a folder.")
    rows = []
    entries = sorted(folder.iterdir(), key=lambda e: e.name.casefold())
    for entry in entries[:500]:
        try:
            details = entry.stat()
        except OSError:
            continue
        rows.append(
            {
                "name": entry.name,
                "folder": entry.is_dir(),
                "bytes": details.st_size,
                "modified": datetime.fromtimestamp(details.st_mtime).isoformat(
                    timespec="minutes"
                ),
            }
        )
    return {"path": str(folder), "total": len(entries), "items": rows}


@tool()
def find_files(folder: str, name_contains: str) -> dict[str, Any]:
    """Search a folder and its subfolders by name (up to 100 results)."""
    root = _existing(folder)
    wanted = name_contains.casefold()
    deadline = time.monotonic() + 40
    found: list[str] = []
    for current, folders, files in os.walk(root):
        for name in folders + files:
            if wanted in name.casefold():
                found.append(os.path.join(current, name))
                if len(found) == 100:
                    return {"results": found, "complete": False}
        if time.monotonic() > deadline:
            return {"results": found, "complete": False}
    return {"results": found, "complete": True}


@tool(risk=_read_risk)
def read_text_file(path: str) -> dict[str, Any]:
    """Read a text file."""
    file = _existing(path)
    if not file.is_file():
        raise ToolError("That is a folder, not a file.")
    with file.open("rb") as stream:
        data = stream.read(MAX_READ_BYTES + 1)
    truncated = len(data) > MAX_READ_BYTES
    data = data[:MAX_READ_BYTES]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    elif b"\0" in data:
        raise ToolError("That is not a text file.")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    return {"text": text, "truncated": truncated}


@tool(risk=_write_risk)
def write_text_file(path: str, text: str) -> str:
    """Create a text file, or replace all the text in an existing one."""
    file = _path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return f"Saved {file}"


@tool(risk=_write_risk)
def create_folder(path: str) -> str:
    """Create a folder."""
    folder = _path(path)
    folder.mkdir(parents=True, exist_ok=True)
    return f"Folder ready: {folder}"


@tool(risk=_transfer_risk, timeout=600)
def copy_item(source: str, destination: str) -> str:
    """Copy a file or folder. Never overwrites."""
    item = _existing(source)
    target = _new_destination(item, destination)
    if item.is_dir():
        shutil.copytree(item, target)
    else:
        shutil.copy2(item, target)
    return f"Copied to {target}"


@tool(risk=_transfer_risk, timeout=600)
def move_item(source: str, destination: str) -> str:
    """Move or rename a file or folder. Never overwrites."""
    item = _existing(source)
    target = _new_destination(item, destination)
    shutil.move(item, target)
    return f"Moved to {target}"


@tool(risk=Risk.SENSITIVE, timeout=300)
def delete_item(path: str) -> str:
    """Move a file or folder to the Recycle Bin."""
    item = _existing(path)
    home = Path.home().resolve()
    if item == Path(item.anchor) or home.is_relative_to(item) or _is_protected(item):
        raise ToolError("That location is protected and cannot be deleted.")
    send2trash(str(item))
    return f"Moved to the Recycle Bin: {item}"