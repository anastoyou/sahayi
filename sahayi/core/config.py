"""User settings, stored as JSON, with API keys kept in Windows Credential Manager."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

log = logging.getLogger(__name__)

CREDENTIAL_PREFIX = "Sahayi/"
ERROR_NOT_FOUND = 1168


def data_dir() -> Path:
    """Folder for settings, memory, logs and user plugins."""
    override = os.environ.get("SAHAYI_DATA_DIR")
    if override:
        path = Path(override)
    else:
        path = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Sahayi"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    provider: Literal["gemini", "openai", "anthropic", "ollama", "custom"] = "gemini"
    model: str = ""
    base_url: str = ""
    permission_mode: Literal["ask_sensitive", "ask_changes"] = "ask_sensitive"
    max_steps: int = Field(default=60, ge=1, le=1000)
    speech_provider: Literal["gemini", "openai"] = "gemini"
    speech_model: str = ""
    speak_replies: bool = True
    voice_english: str = "en-US-AriaNeural"
    voice_malayalam: str = "ml-IN-SobhanaNeural"

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or data_dir() / "settings.json"
        if not path.exists():
            return cls()
        try:
            return cls.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValidationError, OSError, UnicodeDecodeError) as exc:
            log.warning("Could not read %s, using default settings: %s", path, exc)
            return cls()

    def save(self, path: Path | None = None) -> None:
        path = path or data_dir() / "settings.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(path)


def set_api_key(provider: str, key: str) -> None:
    """Store a key encrypted for the current Windows user."""
    import win32cred

    win32cred.CredWrite(
        {
            "Type": win32cred.CRED_TYPE_GENERIC,
            "TargetName": CREDENTIAL_PREFIX + provider,
            "UserName": provider,
            "CredentialBlob": key,
            "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
        },
        0,
    )


def get_api_key(provider: str) -> str | None:
    import pywintypes
    import win32cred

    try:
        credential = win32cred.CredRead(
            CREDENTIAL_PREFIX + provider, win32cred.CRED_TYPE_GENERIC
        )
    except pywintypes.error as exc:
        if exc.winerror == ERROR_NOT_FOUND:
            return os.environ.get(f"{provider.upper()}_API_KEY")
        raise
    return credential["CredentialBlob"].decode("utf-16-le")


def delete_api_key(provider: str) -> None:
    import pywintypes
    import win32cred

    try:
        win32cred.CredDelete(
            CREDENTIAL_PREFIX + provider, win32cred.CRED_TYPE_GENERIC, 0
        )
    except pywintypes.error as exc:
        if exc.winerror != ERROR_NOT_FOUND:
            raise