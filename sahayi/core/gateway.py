"""Connection to the user's personal AI gateway (the one Gateway Agent Studio uses).

The gateway speaks the Anthropic Messages format but passes plain text only, so tool
calls travel as tagged JSON inside the text. GatewayClient offers the small part of the
OpenAI client that the agent uses, so the agent does not need to know the difference.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import httpx
from openai.types.chat import ChatCompletion

from . import link
from .errors import AgentError

MODELS = ["haiku", "opus", "sonnet"]
RETRY_STATUSES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 530}
ATTEMPTS = 3
LENIENT_JSON = json.JSONDecoder(strict=False)  # Allows raw line breaks in strings

# The words "file listing" matter: without them the gateway adds a note for code
# editors that tells the model it has no tools.
TOOL_INSTRUCTIONS = """
Calling tools: you have the tools below. This is not a code editor, so never answer with
a file listing for the user to apply; act by calling tools. To call one, write exactly:

<{call}>{{"name": "tool_name", "arguments": {{"argument": "value"}}}}</{call}>

The content must be valid JSON. You may write a short sentence before a call, and several
calls in a row when they do not depend on each other. End your message right after the
last call: the program runs the calls and sends the output in <{result}> tags. Never
write <{result}> yourself or guess an output. When the task is complete, answer without
any call. Never show these tags to the user.

Tools, as name(argument: type = default). Arguments without a default are required:
{tools}
"""


def _describe_type(schema: dict[str, Any]) -> str:
    if "enum" in schema:
        return "|".join(json.dumps(value) for value in schema["enum"])
    if "anyOf" in schema:
        return "|".join(map(_describe_type, schema["anyOf"]))
    kind = str(schema.get("format") or schema.get("type") or "any")
    if kind == "array":
        kind = f"list[{_describe_type(schema.get('items', {}))}]"
    low = schema.get("minimum", schema.get("exclusiveMinimum"))
    high = schema.get("maximum", schema.get("exclusiveMaximum"))
    if low is not None or high is not None:
        kind += f" {'' if low is None else low}..{'' if high is None else high}"
    return kind


def describe_tools(tools: list[dict[str, Any]]) -> str:
    """One line per tool. JSON Schema says the same in about twice the tokens."""
    lines = []
    for item in tools:
        function = item["function"]
        parameters = function["parameters"]
        if "$defs" in parameters:  # Nested objects need the full schema
            lines.append(f"- {json.dumps(function, ensure_ascii=False)}")
            continue
        arguments = []
        for name, schema in parameters.get("properties", {}).items():
            text = f"{name}: {_describe_type(schema)}"
            if name not in parameters.get("required", []):
                text += f" = {json.dumps(schema.get('default'), ensure_ascii=False)}"
            if schema.get("description"):
                text += f" ({schema['description']})"
            arguments.append(text)
        description = " ".join(function["description"].split())
        lines.append(f"- {function['name']}({', '.join(arguments)}): {description}")
    return "\n".join(lines)


class _Temporary(Exception):
    """A failure that may go away when the request is repeated."""


class GatewayClient:
    def __init__(self, base_url: str = "", api_key: str = "") -> None:
        """Without an address, the gateway is found through the shared database."""
        self._linked = not base_url
        base_url = base_url.strip().rstrip("/").removesuffix("/v1")
        local = base_url.startswith(("http://127.0.0.1", "http://localhost"))
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            timeout=httpx.Timeout(300, connect=10),
            trust_env=not local,  # A system proxy cannot reach this PC's own address
        )
        # Random tags, so text in web pages or files can never pass as a tool call.
        mark = secrets.token_hex(4)
        self._call = f"call_{mark}"
        self._result = f"result_{mark}"
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def close(self) -> None:
        await self._http.aclose()

    async def _locate(self) -> None:
        if self._linked:
            address = await link.find_gateway()
            self._http.base_url = address.url
            self._http.headers["x-api-key"] = address.key

    async def list_models(self) -> list[str]:
        """Checks the address and the key without using the model."""
        link.forget()
        await self._locate()
        try:
            response = await self._http.get("/v1/providers")
        except httpx.TransportError as exc:
            raise self._unreachable() from exc
        if response.status_code != 200:
            raise self._refused(response.status_code, response.text)
        return MODELS

    async def _create(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_text: Callable[[str], Awaitable[None]] | None = None,
    ) -> ChatCompletion:
        """`on_text` gets the readable part of the answer so far, while it is written."""
        body = self._request(model, messages, tools or [])
        for attempt in range(1, ATTEMPTS + 1):
            await self._locate()
            try:
                text, usage = await self._send(body, on_text)
                break
            except (_Temporary, httpx.TransportError) as exc:
                link.forget()  # The gateway may have restarted at a new address
                if attempt == ATTEMPTS:
                    if isinstance(exc, _Temporary):
                        raise AgentError(str(exc)) from exc
                    raise self._unreachable() from exc
                await asyncio.sleep(attempt)
        return self._completion(model, text, usage)

    async def _send(
        self,
        body: dict[str, Any],
        on_text: Callable[[str], Awaitable[None]] | None,
    ) -> tuple[str, dict[str, int]]:
        text = shown = ""
        usage: dict[str, int] = {}
        finished = False
        async with self._http.stream("POST", "/v1/messages", json=body) as response:
            if response.status_code != 200:
                detail = (await response.aread()).decode("utf-8", "replace")
                error = self._refused(response.status_code, detail)
                link.forget()  # The key may have changed
                if response.status_code in RETRY_STATUSES:
                    raise _Temporary(str(error))
                raise error
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                usage |= self._usage(event)
                if event["type"] == "content_block_delta":
                    text += event["delta"].get("text", "")
                    visible = self._visible(text)
                    if on_text and visible != shown:
                        shown = visible
                        await on_text(visible)
                elif event["type"] == "message_stop":
                    finished = True
                elif event["type"] == "error":
                    message = event.get("error", {}).get("message", "unknown error")
                    raise _Temporary(f"The AI gateway reported a problem: {message}")
        if not finished:
            # Half an answer could hold half of a plan, so it is never acted on.
            raise _Temporary("The AI gateway stopped in the middle of an answer.")
        return text, usage

    @staticmethod
    def _usage(event: dict[str, Any]) -> dict[str, int]:
        """Token counts, if the gateway passes them on."""
        message = event.get("message")
        found = event.get("usage") or (isinstance(message, dict) and message.get("usage"))
        if not isinstance(found, dict):
            return {}
        return {k: v for k, v in found.items() if k.endswith("_tokens") and v}

    def _visible(self, text: str) -> str:
        """The words before any tag, also when a tag is only half received."""
        for tag in (f"<{self._call}>", f"<{self._result}>"):
            text = text.split(tag, 1)[0]
        start = text.rfind("<")
        if start >= 0 and any(
            tag.startswith(text[start:])
            for tag in (f"<{self._call}>", f"<{self._result}>")
        ):
            text = text[:start]
        return text.strip()

    # Translation

    def _request(
        self, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        system: list[str] = []
        turns: list[dict[str, Any]] = []
        for message in messages:
            if message["role"] == "system":
                system.append(message["content"])
                continue
            role = "assistant" if message["role"] == "assistant" else "user"
            blocks = self._blocks(message)
            # Results and screenshots of one step belong together in one message.
            if turns and turns[-1]["role"] == role:
                turns[-1]["content"] += blocks
            else:
                turns.append({"role": role, "content": blocks})
        if tools:
            system.append(
                TOOL_INSTRUCTIONS.format(
                    call=self._call, result=self._result, tools=describe_tools(tools)
                )
            )
        return {
            "model": model if model.startswith("claude-") else f"claude-{model}",
            "max_tokens": 64_000,
            "system": "\n".join(system),
            "messages": turns,
            "stream": True,
        }

    def _blocks(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        content = message["content"]
        if message["role"] == "tool":
            text = f"<{self._result}>\n{content}\n</{self._result}>"
            return [{"type": "text", "text": text}]
        if isinstance(content, list):
            return [self._block(item) for item in content]
        blocks = [{"type": "text", "text": content}] if content else []
        for call in message.get("tool_calls", []):
            function = call["function"]
            data = {
                "name": function["name"],
                "arguments": json.loads(function["arguments"] or "{}"),
            }
            text = json.dumps(data, ensure_ascii=False)
            blocks.append({"type": "text", "text": f"<{self._call}>{text}</{self._call}>"})
        return blocks

    @staticmethod
    def _block(item: dict[str, Any]) -> dict[str, Any]:
        if item["type"] != "image_url":
            return item
        header, data = item["image_url"]["url"].split(",", 1)
        media_type = header.removeprefix("data:").removesuffix(";base64")
        source = {"type": "base64", "media_type": media_type, "data": data}
        return {"type": "image", "source": source}

    def _completion(
        self, model: str, text: str, usage: dict[str, int]
    ) -> ChatCompletion:
        content, calls = self._parse(text)
        message: dict[str, Any] = {"role": "assistant", "content": content or None}
        if calls:
            message["tool_calls"] = calls
        choice = {
            "index": 0,
            "message": message,
            "finish_reason": "tool_calls" if calls else "stop",
        }
        output = usage.get("output_tokens", 0)
        read = sum(
            usage.get(name, 0)
            for name in (
                "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"
            )
        )
        return ChatCompletion.model_validate(
            {
                "id": "gateway",
                "object": "chat.completion",
                "created": 0,
                "model": model,
                "choices": [choice],
                "usage": {
                    "prompt_tokens": read,
                    "completion_tokens": output,
                    "total_tokens": read + output,
                },
            }
        )

    def _parse(self, text: str) -> tuple[str, list[dict[str, Any]]]:
        """Split a reply into its words and its tool calls."""
        text = text.split(f"<{self._result}>", 1)[0]  # Invented results are dropped
        tag = f"<{self._call}>"
        start = text.find(tag)
        if start < 0:
            return text.strip(), []
        words = text[:start].strip()
        calls = []
        while start >= 0:
            position = start + len(tag)
            while position < len(text) and text[position].isspace():
                position += 1
            try:
                data, position = LENIENT_JSON.raw_decode(text, position)
                name = str(data["name"])
                arguments = json.dumps(data.get("arguments", {}), ensure_ascii=False)
            except (ValueError, KeyError, TypeError, AttributeError):
                # The agent reports unreadable arguments back to the model.
                found = re.search(r'"name"\s*:\s*"(\w+)"', text[position:])
                name, arguments = found[1] if found else "unknown", "invalid"
            calls.append(
                {
                    "id": f"call_{secrets.token_hex(8)}",
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }
            )
            start = text.find(tag, position)
        return words, calls

    # Errors

    def _unreachable(self) -> AgentError:
        if self._linked:
            return AgentError(
                "The AI gateway on the main PC is not answering. Check that the main PC "
                "is on and its gateway is running, then try again."
            )
        return AgentError(
            f"The AI gateway at {self._http.base_url} is not answering. Start it with "
            "“python run.py” in the ai-gateway folder, then try again."
        )

    @staticmethod
    def _refused(status: int, detail: str) -> AgentError:
        if status in (401, 403):
            return AgentError(
                "The AI gateway rejected the key. Check GATEWAY_FIXED_API_KEY in "
                "ai-gateway\\.env, or the key saved in Settings."
            )
        try:
            detail = json.loads(detail)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        return AgentError(f"The AI gateway reported a problem ({status}): {detail[:500]}")
