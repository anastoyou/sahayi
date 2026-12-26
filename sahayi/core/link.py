"""Finds the AI gateway from another PC.

The gateway saves its current public address in a Neon database every time it starts.
`python -m sahayi.share` adds the gateway's key there and writes LINK_FILE, which holds
a database login that can only read those two values. A PC with that file needs no setup.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import GATEWAY_ENV
from .errors import AgentError

LINK_FILE = Path(__file__).resolve().parents[2] / "gateway-link.json"
FIND_GATEWAY = """
SELECT t.url, a.api_key FROM gateway_tunnels t JOIN sahayi_access a USING (instance)
WHERE t.instance = $1
"""


@dataclass(frozen=True)
class Address:
    url: str
    key: str


_known: Address | None = None


def in_use() -> bool:
    """Whether this PC reaches the gateway through the database."""
    return LINK_FILE.exists() and not GATEWAY_ENV.exists()


def sql_request(database: str, query: str, params: list[str]) -> dict[str, Any]:
    """Arguments for a query over HTTPS, which needs no database driver."""
    return {
        "url": f"https://{urlsplit(database).hostname}/sql",
        "headers": {"Neon-Connection-String": database},
        "json": {"query": query, "params": params},
    }


async def find_gateway() -> Address:
    """The gateway's current address and key, remembered until forget() is called."""
    global _known
    if _known:
        return _known
    try:
        link = json.loads(LINK_FILE.read_text(encoding="utf-8"))
        request = sql_request(link["database"], FIND_GATEWAY, [link["instance"]])
    except (OSError, ValueError, KeyError) as exc:
        raise AgentError(
            "The file gateway-link.json is damaged. Copy it again from the main PC."
        ) from exc
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            response = await http.post(**request)
    except httpx.TransportError as exc:
        raise AgentError(
            "Could not look up the AI gateway. Check the internet connection."
        ) from exc
    if response.status_code != 200:
        raise AgentError(
            f"The database refused to give the AI gateway's address ({response.status_code}). "
            "Copy a new gateway-link.json from the main PC."
        )
    rows = response.json()["rows"]
    if not rows:
        raise AgentError("The AI gateway has not been shared from the main PC yet.")
    _known = Address(rows[0]["url"], rows[0]["api_key"])
    return _known


def forget() -> None:
    """Look the gateway up again next time. Its address changes when it restarts."""
    global _known
    _known = None
