"""Decides which tool calls need the user's approval."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any


class Risk(IntEnum):
    SAFE = 0  # Only reads information
    CHANGE = 1  # Changes something that is easy to undo
    SENSITIVE = 2  # Destructive, private, or hard to undo


@dataclass(frozen=True)
class ApprovalRequest:
    tool: str
    description: str
    arguments: dict[str, Any]
    risk: Risk


Approver = Callable[[ApprovalRequest], Awaitable[bool]]


async def deny_all(_: ApprovalRequest) -> bool:
    """Default approver: without a user interface, nothing risky may run."""
    return False


@dataclass
class PermissionGate:
    """Asks before sensitive calls, before every change, or ("allow_all") never."""

    approver: Approver = deny_all
    mode: str = "ask_sensitive"
    history: list[tuple[ApprovalRequest, bool]] = field(default_factory=list)

    def needs_approval(self, risk: Risk) -> bool:
        if self.mode == "allow_all":
            return False
        threshold = Risk.CHANGE if self.mode == "ask_changes" else Risk.SENSITIVE
        return risk >= threshold

    async def check(self, request: ApprovalRequest) -> bool:
        if not self.needs_approval(request.risk):
            return True
        approved = bool(await self.approver(request))
        self.history.append((request, approved))
        return approved