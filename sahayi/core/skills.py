"""Skills: written instructions that the model reads only when a task needs them.

A skill is a folder with a SKILL.md file, in the same basic format as OpenClaw's skills.
Only names and descriptions are part of every request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .config import data_dir

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MAX_LISTED = 40
MAX_DESCRIPTION = 160


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    text: str


def folder() -> Path:
    return data_dir() / "skills"


def _parse(path: Path) -> Skill | None:
    try:
        content = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    match = re.match(r"---\s*\n(.*?)\n---\s*(?:\n|$)(.*)", content, re.DOTALL)
    if not match or not NAME.fullmatch(path.parent.name):
        return None
    found = re.search(r"^description:[ \t]*(\S.*)$", match[1], re.MULTILINE)
    if not found:
        return None
    description = found[1].strip().strip("\"'")[:MAX_DESCRIPTION]
    return Skill(path.parent.name, description, match[2].strip())


def load() -> dict[str, Skill]:
    skills = map(_parse, sorted(folder().glob("*/SKILL.md")))
    return {skill.name: skill for skill in skills if skill}


def save(name: str, description: str, text: str) -> Path:
    if not NAME.fullmatch(name):
        raise ValueError("Use small English letters, digits and hyphens in the name.")
    description = " ".join(description.split())[:MAX_DESCRIPTION]
    if not description or not text.strip():
        raise ValueError("A skill needs a description and instructions.")
    path = folder() / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{text.strip()}\n",
        encoding="utf-8",
    )
    return path


def prompt() -> str:
    skills = list(load().values())[:MAX_LISTED]
    if not skills:
        return ""
    lines = "\n".join(f"- {skill.name}: {skill.description}" for skill in skills)
    return (
        "\nSkills, which are instructions for certain tasks. If one fits, call read_skill "
        f"before you start:\n{lines}\n"
    )
