"""Connections to AI services: the personal gateway, or any OpenAI-style service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import openai

from . import link
from .config import Settings, get_api_key
from .errors import AgentError
from .gateway import GatewayClient


@dataclass(frozen=True)
class Provider:
    label: str
    base_url: str
    default_model: str = ""
    needs_key: bool = True


PROVIDERS = {
    "gateway": Provider("My AI gateway (Claude)", "http://127.0.0.1:8787", "opus"),
    "gemini": Provider(
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "gemini-3.8-flash",
    ),
    "openai": Provider("OpenAI", "https://api.openai.com/v1/"),
    "anthropic": Provider("Anthropic", "https://api.anthropic.com/v1/"),
    "ollama": Provider("Ollama", "http://localhost:11434/v1/", needs_key=False),
    "custom": Provider("Custom service", "", needs_key=False),
}


def create_client(
    settings: Settings, provider: str | None = None
) -> openai.AsyncOpenAI | GatewayClient:
    name = provider or settings.provider
    details = PROVIDERS[name]
    # A custom address belongs to the main provider only.
    override = settings.base_url if name == settings.provider else ""
    base_url = override or details.base_url
    if not base_url:
        raise AgentError("Enter the address of the AI service in Settings.")
    if name == "gateway" and not override and link.in_use():
        return GatewayClient()
    key = get_api_key(name)
    if details.needs_key and not key:
        raise AgentError(f"Add your {details.label} API key in Settings first.")
    if name == "gateway":
        return GatewayClient(base_url, key)
    return openai.AsyncOpenAI(
        api_key=key or "not-needed", base_url=base_url, timeout=120, max_retries=3
    )


def model_name(settings: Settings) -> str:
    model = settings.model or PROVIDERS[settings.provider].default_model
    if not model:
        raise AgentError("Choose an AI model in Settings first.")
    return model


async def list_models(settings: Settings) -> list[str]:
    """Models this key can use. Also serves as a connection test."""
    client = create_client(settings)
    try:
        if isinstance(client, GatewayClient):
            return await client.list_models()
        page = await client.models.list()
        return sorted(item.id.removeprefix("models/") for item in page.data)
    except openai.OpenAIError as exc:
        raise friendly_error(exc) from exc
    finally:
        await client.close()


def friendly_error(exc: Exception) -> AgentError:
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        text = "The AI service rejected the API key. Check it in Settings."
    elif isinstance(exc, openai.RateLimitError):
        text = "The AI service's usage limit was reached. Wait a while, then try again."
    elif isinstance(exc, openai.NotFoundError):
        text = "The AI model was not found. Choose another one in Settings."
    elif isinstance(exc, openai.APITimeoutError):
        text = "The AI service took too long to answer. Try again."
    elif isinstance(exc, openai.APIConnectionError):
        text = "Could not reach the AI service. Check the internet connection."
    else:
        text = f"The AI service reported a problem: {str(exc)[:500]}"
    return AgentError(text)


def simplify_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop JSON Schema keywords that some services reject."""
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key in ("title", "additionalProperties"):
            continue
        if key == "properties":
            # Keys in here are argument names, so all of them are kept.
            value = {name: simplify_schema(item) for name, item in value.items()}
        elif isinstance(value, dict) and key != "default":
            value = simplify_schema(value)
        elif key in ("anyOf", "allOf", "oneOf"):
            value = [simplify_schema(item) for item in value]
        result[key] = value
    return result