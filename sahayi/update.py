"""Finds new versions of Sahayi, and lets a copy on another PC replace itself.

`python -m sahayi.share` on the main PC puts the new version into the gateway's Neon
database. Other PCs see it there with the login they already have, which can only read. A
folder made with Git gets the new version from its repository instead.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import psutil

from . import __version__
from .core.config import data_dir
from .core.errors import AgentError
from .core.link import LINK_FILE, sql_request

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
FIND_UPDATE = "SELECT version, sha256 FROM sahayi_update WHERE instance = $1"
GET_UPDATE = "SELECT package FROM sahayi_update WHERE instance = $1 AND sha256 = $2"
NOT_SHARED = ("42P01", "42501")  # The table is missing, or still closed for this login
FIRST_CHECK = 20  # Seconds after the start
NEXT_CHECK = 6 * 60 * 60
END_SECONDS = 60
ASIDE = ".old-version"
HIDDEN = subprocess.CREATE_NO_WINDOW


# The newest version


@dataclass(frozen=True)
class Release:
    version: str
    digest: str


def _ask(query: str, *params: str) -> dict[str, Any] | None:
    """The first row of an answer from the database that gateway-link.json leads to."""
    if not LINK_FILE.exists():
        raise AgentError("Copy gateway-link.json from the main PC into Sahayi's folder.")
    link = json.loads(LINK_FILE.read_text(encoding="utf-8"))
    request = sql_request(link["database"], query, [link["instance"], *params])
    response = httpx.post(**request, timeout=60)
    if response.status_code != 200:
        if response.json().get("code") in NOT_SHARED:
            return None
        raise AgentError(
            f"The database did not answer ({response.status_code}). If this stays, copy a "
            "new gateway-link.json from the main PC."
        )
    rows = response.json()["rows"]
    return rows[0] if rows else None


def latest() -> Release | None:
    row = _ask(FIND_UPDATE)
    return Release(row["version"], row["sha256"]) if row else None


def is_newer(version: str, than: str = __version__) -> bool:
    def numbers(text: str) -> list[int]:
        return [int(part) for part in re.findall(r"\d+", text)]

    return numbers(version) > numbers(than)


# Installing it


def updates_folder() -> Path:
    return data_dir() / "updates"


def install(release: Release, root: Path = ROOT) -> None:
    """Replace the files, and start what opens Sahayi again after this copy has quit."""
    if (root / ".git").exists():
        _pull(release, root)
    else:
        new = _download(release)
        _try_out(new, root)
        take_place(new, root)
    _start_helper(root)


def _start_helper(root: Path) -> None:
    subprocess.Popen(
        [sys.executable, "-m", "sahayi.update", str(os.getpid())], cwd=root,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
    )


def _pull(release: Release, root: Path) -> None:
    def git(*arguments: str) -> str:
        try:
            done = subprocess.run(
                ["git", *arguments], cwd=root, stdin=subprocess.DEVNULL,
                capture_output=True, encoding="utf-8", errors="replace", timeout=120,
                creationflags=HIDDEN,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
            )
        except FileNotFoundError as exc:
            raise AgentError("Git is not installed, so this folder cannot update.") from exc
        if done.returncode:
            reason = done.stderr.strip()[-300:]
            raise AgentError(f"Git could not update this folder: {reason}")
        return done.stdout

    if git("status", "--porcelain", "--untracked-files=no"):
        raise AgentError("Files in this folder were changed, so it was not updated.")
    git("pull", "--ff-only")
    text = (root / "sahayi" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'__version__ = "(.+)"', text)
    if not found or is_newer(release.version, found[1]):
        raise AgentError(f"Version {release.version} is not in the Git repository yet.")


def _download(release: Release) -> Path:
    """Fetch the new version, and refuse a package that is not the shared one."""
    row = _ask(GET_UPDATE, release.digest)
    data = base64.b64decode(row["package"]) if row else b""
    if hashlib.sha256(data).hexdigest() != release.digest:
        raise AgentError("The new version arrived damaged, so it was not used. Try again.")
    folder = updates_folder()
    shutil.rmtree(folder, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        package.extractall(folder)
    return folder / "Sahayi"


def _try_out(new: Path, root: Path) -> None:
    """Before this version closes, make sure that the new one loads."""
    if (new / "requirements.txt").read_bytes() != (root / "requirements.txt").read_bytes():
        return  # start.bat has to install its packages first
    done = subprocess.run(
        [sys.executable, "-c", "import sahayi.__main__"], cwd=new, stdin=subprocess.DEVNULL,
        capture_output=True, encoding="utf-8", errors="replace", timeout=120,
        creationflags=HIDDEN,
    )
    if done.returncode:
        log.error("The new version does not load: %s", done.stderr)
        raise AgentError("The new version does not start, so this one was kept.")


def take_place(new: Path, folder: Path) -> None:
    """Replace Sahayi's own files and keep all others. Undone if a step fails."""
    aside = folder / ASIDE
    shutil.rmtree(aside, ignore_errors=True)
    aside.mkdir()
    names: list[str] = []
    try:
        for item in new.iterdir():
            place = folder / item.name
            if place.exists():
                place.rename(aside / item.name)
            names.append(item.name)
            if item.is_dir():
                shutil.copytree(item, place)
            else:
                shutil.copy2(item, place)
    except OSError:
        for name in names:
            place = folder / name
            if place.is_dir():
                shutil.rmtree(place, ignore_errors=True)
            else:
                place.unlink(missing_ok=True)
        for old in aside.iterdir():
            old.rename(folder / old.name)
        aside.rmdir()  # Only when everything is back
        raise
    shutil.rmtree(aside, ignore_errors=True)


def start_again(pid: int) -> None:
    """Open Sahayi once the copy that has updated itself is gone."""
    try:
        psutil.Process(pid).wait(END_SECONDS)
    except psutil.Error:
        pass  # It has already ended, or it is stuck and the new copy only shows it
    installed = ROOT / ".venv" / "installed.txt"
    wanted = (ROOT / "requirements.txt").read_bytes()
    if installed.exists() and installed.read_bytes() == wanted:
        subprocess.Popen([sys.executable, "-m", "sahayi"], cwd=ROOT)
    else:  # It shows how the new packages are installed
        subprocess.Popen(
            ["cmd.exe", "/c", str(ROOT / "start.bat")], cwd=ROOT,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )


# For the running app


class Updater:
    """Looks for new versions, and installs one when the user asks for it."""

    def __init__(
        self,
        tell: Callable[[dict[str, Any]], Awaitable[None]],
        is_busy: Callable[[], bool],
    ) -> None:
        self._tell = tell
        self._is_busy = is_busy
        self.release: Release | None = None  # Only a newer one
        self.installing = False
        self.problem = ""

    def state(self) -> dict[str, Any]:
        return {
            "version": self.release.version if self.release else "",
            "installing": self.installing,
            "problem": self.problem,
        }

    async def _changed(self) -> None:
        await self._tell({"type": "update", **self.state()})

    async def watch(self, wanted: Callable[[], bool]) -> None:
        await asyncio.sleep(FIRST_CHECK)
        while True:
            if wanted() and LINK_FILE.exists():
                try:
                    await self.check()
                except AgentError as exc:
                    log.info("%s", exc)
            await asyncio.sleep(NEXT_CHECK)

    async def check(self) -> None:
        if self.installing:
            return
        try:
            release = await asyncio.to_thread(latest)
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("Could not look for a new version: %s", exc)
            raise AgentError(
                "Could not look for a new version. Check the internet connection."
            ) from exc
        self.release = release if release and is_newer(release.version) else None
        await self._changed()

    def require_update(self) -> Release:
        if self.installing:
            raise AgentError("The update has already started.")
        if self.release is None:
            raise AgentError("There is no new version.")
        return self.release

    async def install(self, leave: Callable[[], None]) -> None:
        release = self.require_update()
        self.installing, self.problem = True, ""
        try:
            await self._changed()
            while self._is_busy():
                await asyncio.sleep(0.5)
            await asyncio.to_thread(install, release)
        except (
            AgentError, OSError, httpx.HTTPError, subprocess.SubprocessError, ValueError,
            zipfile.BadZipFile,
        ) as exc:
            log.exception("The update failed")
            self.installing = False
            self.problem = str(exc) if isinstance(exc, AgentError) else f"It failed: {exc}"
            await self._changed()
        else:
            leave()


if __name__ == "__main__":
    start_again(int(sys.argv[1]))
