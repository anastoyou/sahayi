"""Private local server between the interface and the assistant.

It listens on this PC only, and every request needs a random token that changes
each time the app starts, so web pages and other programs cannot give it orders.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .core.agent import Agent
from .core.config import Settings, data_dir, delete_api_key, get_api_key, set_api_key
from .core import link
from .core.memory import MemoryStore
from .core.permissions import ApprovalRequest, PermissionGate
from .core.providers import PROVIDERS, AgentError, list_models
from .core.registry import ToolRegistry
from .core.voice import Recorder, synthesize, transcribe

log = logging.getLogger(__name__)

WEB = Path(__file__).with_name("web")
WEB_FILES = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; connect-src 'self' ws://127.0.0.1:*; media-src blob:; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class ChatBody(BaseModel):
    text: str = Field(min_length=1, max_length=50_000)
    conversation: int | None = None


class RecordBody(BaseModel):
    action: Literal["start", "stop", "cancel"]
    conversation: int | None = None


class ApprovalBody(BaseModel):
    id: str
    approved: bool


class KeyBody(BaseModel):
    key: str = Field(min_length=1, max_length=1000)


class SpeakBody(BaseModel):
    text: str = Field(max_length=20_000)


def history_items(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn stored messages into what the interface shows."""
    results = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
    items: list[dict[str, Any]] = []
    for message in messages:
        if message["role"] == "user":
            items.append({"type": "user", "text": message["content"]})
        elif message["role"] == "assistant":
            calls = message.get("tool_calls", [])
            if message["content"]:
                kind = "progress" if calls else "reply"
                items.append({"type": kind, "text": message["content"]})
            for call in calls:
                result = results.get(call["id"], "Error: Interrupted")
                items.append(
                    {
                        "type": "tool",
                        "id": call["id"],
                        "tool": call["function"]["name"],
                        "arguments": json.loads(call["function"]["arguments"] or "{}"),
                        "ok": not result.startswith("Error: "),
                        "summary": result[:500],
                    }
                )
    return items


class Service:
    """Everything the interface can ask for. Used from the event loop thread."""

    def __init__(self, attention: Callable[[bool], None] = lambda _: None) -> None:
        self.token = secrets.token_urlsafe(32)
        self.attention = attention
        self.settings = Settings.load()
        self.store = MemoryStore()
        self.registry = ToolRegistry()
        self.registry.load_package("sahayi.tools")
        plugins = data_dir() / "plugins"
        plugins.mkdir(exist_ok=True)
        self.plugin_errors = self.registry.load_plugins(plugins)
        self.agent = Agent(self.registry, self.store, self.settings)
        self.busy = False
        self.recording = "off"
        self._record_action = ""
        self._sockets: set[WebSocket] = set()
        self._send_lock = asyncio.Lock()
        self._pending: dict[str, tuple[asyncio.Future, dict[str, Any]]] = {}
        self._tasks: set[asyncio.Task] = set()

    def _start(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # Events

    async def broadcast(self, event: dict[str, Any]) -> None:
        async with self._send_lock:
            for connection in list(self._sockets):
                try:
                    await connection.send_json(event)
                except (RuntimeError, WebSocketDisconnect):
                    self._sockets.discard(connection)

    async def connect(self, connection: WebSocket) -> None:
        await connection.accept()
        async with self._send_lock:
            await connection.send_json(
                {
                    "type": "status",
                    "busy": self.busy,
                    "recording": self.recording,
                    "approvals": [event for _, event in self._pending.values()],
                }
            )
            self._sockets.add(connection)
        try:
            while True:
                await connection.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            self._sockets.discard(connection)

    # Approvals

    async def ask(self, request: ApprovalRequest) -> bool:
        identifier = secrets.token_hex(8)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        event = {
            "type": "approval",
            "id": identifier,
            "tool": request.tool,
            "description": request.description,
            "arguments": json.loads(json.dumps(request.arguments, default=str)),
        }
        self._pending[identifier] = (future, event)
        try:
            await self._set_attention(True)
            await self.broadcast(event)
            approved = await future
            log.info("%s was %s", request.tool, "approved" if approved else "declined")
            return approved
        finally:
            self._pending.pop(identifier, None)
            if not self._pending:
                await self._set_attention(False)
            await self.broadcast({"type": "approval_done", "id": identifier})

    async def _set_attention(self, needed: bool) -> None:
        try:
            await asyncio.to_thread(self.attention, needed)
        except Exception:
            log.exception("Could not change the window position")

    def answer(self, identifier: str, approved: bool) -> bool:
        pending = self._pending.get(identifier)
        if pending is None or pending[0].done():
            return False
        pending[0].set_result(approved)
        return True

    # Conversations

    def has_conversation(self, conversation: int) -> bool:
        return any(row["id"] == conversation for row in self.store.conversations())

    def start_chat(self, text: str, conversation: int | None, note: str = "") -> int:
        text = text.strip()
        if not text:
            raise AgentError("The message is empty.")
        if self.busy:
            raise AgentError("Another task is still running.")
        if conversation is None or not self.has_conversation(conversation):
            conversation = self.store.new_conversation(text)
        self.busy = True
        self._start(self._chat(conversation, text, note))
        return conversation

    async def _chat(self, conversation: int, text: str, note: str) -> None:
        async def emit(event: dict[str, Any]) -> None:
            await self.broadcast({**event, "conversation": conversation})

        try:
            await emit({"type": "user", "text": text})
            gate = PermissionGate(self.ask, self.settings.permission_mode)
            await self.agent.run(conversation, text, gate, emit, note)
        except AgentError as exc:
            await emit({"type": "error", "text": str(exc)})
        except Exception:
            log.exception("The task failed")
            await emit(
                {"type": "error", "text": "Something went wrong. Details are in the log."}
            )
        finally:
            self.busy = False
            await emit({"type": "idle"})

    def stop(self) -> None:
        self.agent.stop()
        self._record_action = "cancel"

    # Voice

    async def record(self, action: str, conversation: int | None) -> None:
        if action != "start":
            self._record_action = action
            return
        if self.busy:
            raise AgentError("Another task is still running.")
        if self.recording != "off":
            raise AgentError("Already listening.")
        self.recording = "listening"
        self._record_action = ""
        recorder = Recorder()
        try:
            await asyncio.to_thread(recorder.start)
        except BaseException:
            self.recording = "off"
            raise
        self._start(self._listen(recorder, conversation))

    async def _set_recording(self, state: str) -> None:
        self.recording = state
        await self.broadcast({"type": "recording", "state": state})

    async def _listen(self, recorder: Recorder, conversation: int | None) -> None:
        text = note = ""
        try:
            await self._set_recording("listening")
            while not self._record_action and not recorder.finished:
                await asyncio.sleep(0.1)
            wav = await asyncio.to_thread(recorder.stop)
            wanted = recorder.heard_speech or self._record_action == "stop"
            if self._record_action != "cancel" and wanted:
                await self._set_recording("transcribing")
                text, note = await transcribe(wav, self.settings)
                if self._record_action == "cancel":
                    text = ""
                elif not text:
                    await self.broadcast(
                        {"type": "notice", "text": "I did not hear any words."}
                    )
        except AgentError as exc:
            await self.broadcast({"type": "notice", "text": str(exc)})
        except Exception:
            log.exception("Voice input failed")
            await self.broadcast({"type": "notice", "text": "Voice input failed."})
        finally:
            await self._set_recording("off")
        if text:
            try:
                self.start_chat(text, conversation, note)
            except AgentError as exc:
                await self.broadcast({"type": "notice", "text": str(exc)})

    # Settings

    def state(self) -> dict[str, Any]:
        return {
            "settings": self.settings.model_dump(),
            "providers": {
                name: {
                    "label": item.label,
                    "default_model": item.default_model,
                    "needs_key": item.needs_key,
                    "has_key": bool(get_api_key(name))
                    or (name == "gateway" and link.in_use()),
                }
                for name, item in PROVIDERS.items()
                if name in ("gateway", self.settings.provider)
            },
            "conversations": self.store.conversations(),
            "tools": len(self.registry.names),
            "plugin_errors": self.plugin_errors,
        }

    def update_settings(self, settings: Settings) -> None:
        settings.save()
        self.settings = settings
        self.agent.settings = settings


def create_app(service: Service) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])

    def valid(token: str) -> bool:
        return secrets.compare_digest(token.encode(), service.token.encode())

    async def authorise(x_sahayi_token: str = Header("")) -> None:
        if not valid(x_sahayi_token):
            raise HTTPException(401, "Not authorised")

    @app.middleware("http")
    async def add_headers(request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.exception_handler(AgentError)
    async def agent_error(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/web/{name}")
    async def web_file(name: str):
        if name not in WEB_FILES:
            raise HTTPException(404, "Not found")
        return FileResponse(WEB / name, media_type=WEB_FILES[name])

    @app.websocket("/ws")
    async def events(websocket: WebSocket, token: str = ""):
        if not valid(token):
            await websocket.close(1008)
            return
        await service.connect(websocket)

    private = [Depends(authorise)]

    @app.get("/api/state", dependencies=private)
    async def state():
        return service.state()

    @app.put("/api/settings", dependencies=private)
    async def settings(body: Settings):
        service.update_settings(body)
        return service.state()

    @app.put("/api/keys/{provider}", dependencies=private)
    async def save_key(provider: str, body: KeyBody):
        if provider not in PROVIDERS:
            raise HTTPException(404, "Unknown provider")
        set_api_key(provider, body.key.strip())
        return {"ok": True}

    @app.delete("/api/keys/{provider}", dependencies=private)
    async def remove_key(provider: str):
        if provider not in PROVIDERS:
            raise HTTPException(404, "Unknown provider")
        delete_api_key(provider)
        return {"ok": True}

    @app.get("/api/models", dependencies=private)
    async def models():
        return await list_models(service.settings)

    @app.post("/api/chat", dependencies=private)
    async def chat(body: ChatBody):
        return {"conversation": service.start_chat(body.text, body.conversation)}

    @app.post("/api/stop", dependencies=private)
    async def stop():
        service.stop()
        return {"ok": True}

    @app.post("/api/approval", dependencies=private)
    async def approval(body: ApprovalBody):
        return {"ok": service.answer(body.id, body.approved)}

    @app.post("/api/record", dependencies=private)
    async def record(body: RecordBody):
        await service.record(body.action, body.conversation)
        return {"ok": True}

    @app.post("/api/speak", dependencies=private)
    async def speak(body: SpeakBody):
        audio = await synthesize(body.text, service.settings)
        return Response(audio, media_type="audio/mpeg")

    @app.get("/api/conversations/{conversation}", dependencies=private)
    async def conversation_items(conversation: int):
        if not service.has_conversation(conversation):
            raise HTTPException(404, "That chat no longer exists")
        return history_items(service.store.messages(conversation))

    @app.delete("/api/conversations/{conversation}", dependencies=private)
    async def delete_conversation(conversation: int):
        if service.busy:
            raise AgentError("Wait for the current task to finish first.")
        service.store.delete_conversation(conversation)
        return {"ok": True}

    @app.get("/api/memories", dependencies=private)
    async def memories():
        return service.store.recall(limit=500)

    @app.delete("/api/memories/{memory}", dependencies=private)
    async def forget(memory: int):
        return {"ok": service.store.forget(memory)}

    return app


class LocalServer:
    """Runs the service on its own thread, beside the app window."""

    def __init__(self, service: Service, port: int = 0) -> None:
        self.service = service
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", port))
        self.port = self._socket.getsockname()[1]
        self.loop: asyncio.AbstractEventLoop | None = None
        self._server = uvicorn.Server(
            uvicorn.Config(
                create_app(service),
                log_config=None,
                access_log=False,  # Connection addresses contain the token
                timeout_graceful_shutdown=2,
            )
        )
        self._thread = threading.Thread(target=self._run, daemon=True)

    @property
    def url(self) -> str:
        # The part after # stays in the interface and is never sent over the network.
        return f"http://127.0.0.1:{self.port}/#{self.service.token}"

    def _run(self) -> None:
        async def serve() -> None:
            self.loop = asyncio.get_running_loop()
            await self._server.serve(sockets=[self._socket])

        asyncio.run(serve())

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 15
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("The local server did not start")
            time.sleep(0.05)

    def stop_task(self) -> None:
        """Emergency stop, callable from any thread."""
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.service.stop)

    def close(self) -> None:
        self.stop_task()
        self._server.should_exit = True
        self._thread.join(5)
        self.service.registry.close()