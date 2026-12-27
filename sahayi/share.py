"""Let other PCs use this PC's AI gateway without any setup: python -m sahayi.share

Run it on the PC with the gateway. It saves the gateway's key in the gateway's own Neon
database, creates a login that can only read the address and the key, and packs Sahayi
with that login into a zip file. Run it again after changing the gateway's key.

It also saves this version of Sahayi there, and other PCs offer it as an update. For that,
raise __version__ in sahayi/__init__.py first.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import secrets
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import __version__
from .core.config import GATEWAY_ENV
from .core.link import FIND_GATEWAY, LINK_FILE, sql_request

ROOT = LINK_FILE.parent
PACKAGE = ROOT / "Sahayi-for-other-PCs.zip"
ROLE = "sahayi_reader"


def _settings() -> dict[str, str]:
    text = GATEWAY_ENV.read_text(encoding="utf-8-sig")
    pairs = re.findall(r"^[ \t]*(\w+)[ \t]*=[ \t]*(\S*)", text, re.MULTILINE)
    return {name: value.strip("\"'") for name, value in pairs}


def _run(database: str, query: str, params: list[str] | None = None) -> list[Any]:
    response = httpx.post(**sql_request(database, query, params or []), timeout=30)
    if response.status_code != 200:
        # The query is left out because it can contain the new password.
        sys.exit(f"The database refused a step: {response.text[:300]}")
    return response.json()["rows"]


def _reader_login(owner: str) -> str:
    """Create the read-only login and return its connection address."""
    password = secrets.token_urlsafe(32)
    exists = _run(owner, "SELECT 1 FROM pg_roles WHERE rolname = $1", [ROLE])
    verb = "ALTER" if exists else "CREATE"
    _run(owner, f"{verb} ROLE {ROLE} LOGIN PASSWORD '{password}'")
    parts = urlsplit(owner)
    host = parts.netloc.rpartition("@")[2]
    return parts._replace(netloc=f"{ROLE}:{password}@{host}").geturl()


def _files() -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    files = {ROOT / name for name in listed.split("\0") if name} - {LINK_FILE}
    return sorted(path for path in files if path.is_file())


def _pack(files: list[Path], target: Path | io.BytesIO) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
        for path in files:
            package.write(path, Path("Sahayi") / path.relative_to(ROOT))


def _offer_update(owner: str, instance: str, files: list[Path]) -> None:
    """Save this version for the other PCs. They keep the link file they have."""
    data = io.BytesIO()
    _pack(files, data)
    digest = hashlib.sha256(data.getvalue()).hexdigest()
    _run(
        owner,
        "CREATE TABLE IF NOT EXISTS sahayi_update (instance TEXT PRIMARY KEY, "
        "version TEXT NOT NULL, sha256 TEXT NOT NULL, package TEXT NOT NULL)",
    )
    before = _run(
        owner, "SELECT version, sha256 FROM sahayi_update WHERE instance = $1", [instance]
    )
    _run(
        owner,
        "INSERT INTO sahayi_update VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (instance) DO UPDATE SET version = EXCLUDED.version, "
        "sha256 = EXCLUDED.sha256, package = EXCLUDED.package",
        [instance, __version__, digest, base64.b64encode(data.getvalue()).decode()],
    )
    _run(owner, f"GRANT SELECT ON sahayi_update TO {ROLE}")
    if before == [{"version": __version__, "sha256": digest}]:
        print(f"Other PCs already had version {__version__} on offer.")
    elif before and before[0]["version"] == __version__:
        print(f"The files have changed, but the version is still {__version__}. PCs that")
        print("have it do not update. Raise it in sahayi/__init__.py and run this again.")
    else:
        print(f"Other PCs now offer version {__version__} as an update.")


def main() -> None:
    settings = _settings()
    owner = settings.get("GATEWAY_NEON_DATABASE_URL")
    key = settings.get("GATEWAY_FIXED_API_KEY")
    instance = settings.get("GATEWAY_INSTANCE_NAME")
    if not (owner and key and instance):
        sys.exit(
            "Set GATEWAY_NEON_DATABASE_URL, GATEWAY_FIXED_API_KEY and "
            f"GATEWAY_INSTANCE_NAME in {GATEWAY_ENV} first."
        )
    _run(
        owner,
        "CREATE TABLE IF NOT EXISTS sahayi_access "
        "(instance TEXT PRIMARY KEY, api_key TEXT NOT NULL)",
    )
    _run(
        owner,
        "INSERT INTO sahayi_access VALUES ($1, $2) "
        "ON CONFLICT (instance) DO UPDATE SET api_key = EXCLUDED.api_key",
        [instance, key],
    )
    # An existing login is kept, so PCs that already have it keep working.
    if LINK_FILE.exists():
        database = json.loads(LINK_FILE.read_text(encoding="utf-8"))["database"]
    else:
        database = _reader_login(owner)
    _run(owner, f"GRANT SELECT ON sahayi_access TO {ROLE}")
    _run(owner, f"GRANT SELECT (instance, url) ON gateway_tunnels TO {ROLE}")
    link = {"database": database, "instance": instance}
    LINK_FILE.write_text(json.dumps(link, indent=2), encoding="utf-8")
    if not _run(database, FIND_GATEWAY, [instance]):
        sys.exit("The gateway has not saved its address yet. Start it, then try again.")
    files = _files()
    _offer_update(owner, instance, files)
    _pack([*files, LINK_FILE], PACKAGE)
    print(f"Ready: {PACKAGE}")
    print("Unzip it on the other PC and double-click start.bat. Anyone who has this file")
    print("can use your AI gateway. If gateway-link.json changed, commit and push it too.")


if __name__ == "__main__":
    main()
