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
from .core.schedule import ScheduleStore
from .core.voice import VOICES, Recorder, synthesize, transcribe
from . import __version__
from .phone import PhoneLink
from .update import Updater
from .window import NoWindow

log = logging.getLogger(__name__)

SCHEDULE_CHECK_SECONDS = 10
SEND_SECONDS = 5
SCHEDULED_NOTE = (
    "[The program started this scheduled task. The user asked for it earlier and may not "
    "be at the PC. If it is a reminder, just say it.]"
)
WEB = Path(__file__).with_name("web")
WEB_FILES = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "common.js": "text/javascript; charset=utf-8",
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
    voice: str = ""  # To hear a voice before choosing it


class FlyoutBody(BaseModel):
    on: bool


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

    def __init__(self, window: NoWindow | None = None) -> None:
        self.token = secrets.token_urlsafe(32)
        self.window = window or NoWindow()
        self.settings = Settings.load()
        self.window.pin(self.settings.keep_on_top)
        self.store = MemoryStore()
        self.schedules = ScheduleStore()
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
        self.phone = PhoneLink(self)
        self.updater = Updater(
            self.broadcast, lambda: self.busy or self.recording != "off"
        )

    def _start(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # Events

    async def broadcast(self, event: dict[str, Any]) -> None:
        async with self._send_lock:
            for connection in list(self._sockets):
                try:
                    # A phone that lost its signal must not hold up the task.
                    await asyncio.wait_for(connection.send_json(event), SEND_SECONDS)
                except (RuntimeError, WebSocketDisconnect, asyncio.TimeoutError):
                    self._sockets.discard(connection)

    async def connect(self, connection: WebSocket) -> None:
        await connection.accept()
        await self.listen_to(connection)

    async def listen_to(self, connection: WebSocket) -> None:
        """Send live events until the other side leaves."""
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
            # The rest of a description is advice for the AI model.
            "description": request.description.split("\n\n")[0],
            "arguments": json.loads(json.dumps(request.arguments, default=str)),
        }
        self._pending[identifier] = (future, event)
        try:
            await self._tell_window(self.window.attention, True)
            await self.broadcast(event)
            approved = await future
            log.info("%s was %s", request.tool, "approved" if approved else "declined")
            return approved
        finally:
            self._pending.pop(identifier, None)
            if not self._pending:
                await self._tell_window(self.window.attention, False)
            await self.broadcast({"type": "approval_done", "id": identifier})

    async def _tell_window(self, change: Callable[[bool], None], on: bool) -> None:
        try:
            await asyncio.to_thread(change, on)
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

    def history(self, conversation: int) -> list[dict[str, Any]]:
        if not self.has_conversation(conversation):
            raise HTTPException(404, "That chat no longer exists")
        return history_items(self.store.messages(conversation))

    def start_chat(
        self,
        text: str,
        conversation: int | None,
        note: str = "",
        from_phone: bool = False,
    ) -> int:
        text = text.strip()
        if not text:
            raise AgentError("The message is empty.")
        if self.busy:
            raise AgentError("Another task is still running.")
        if conversation is None or not self.has_conversation(conversation):
            conversation = self.store.new_conversation(text)
        self.busy = True
        self._start(self._chat(conversation, text, note, from_phone))
        return conversation

    async def _chat(
        self, conversation: int, text: str, note: str, from_phone: bool
    ) -> None:
        details = {"conversation": conversation, "from_phone": from_phone}

        async def emit(event: dict[str, Any]) -> None:
            await self.broadcast({**event, **details})

        try:
            await self._tell_window(self.window.working, True)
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
            await self._tell_window(self.window.working, False)
            self.busy = False
            await emit({"type": "idle"})

    async def run_schedules(self) -> None:
        """Start scheduled tasks when their time comes, one at a time."""
        while True:
            try:
                if not self.busy and self.recording == "off":
                    await self.start_scheduled()
            except Exception:
                log.exception("A scheduled task could not start")
            await asyncio.sleep(SCHEDULE_CHECK_SECONDS)

    async def start_scheduled(self) -> None:
        item = self.schedules.take_due()
        if item is None:
            return
        if item["late"]:
            text = f"Missed, because Sahayi was closed or busy at {item['due']}."
            chat = self.store.new_conversation(f"Missed: {item['task']}")
            self.store.add_message(chat, {"role": "user", "content": item["task"]})
            self.store.add_message(chat, {"role": "assistant", "content": text})
            text = f"{text} Task: {item['task'][:200]}"
        else:
            self.start_chat(item["task"], None, SCHEDULED_NOTE)
            text = f"Scheduled task started: {item['task'][:200]}"
        await self.broadcast({"type": "notice", "text": text})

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

    async def _set_recording(self, state: str, nothing_said: bool = False) -> None:
        self.recording = state
        event = {"type": "recording", "state": state, "nothing_said": nothing_said}
        await self.broadcast(event)

    async def _listen(self, recorder: Recorder, conversation: int | None) -> None:
        text = note = ""
        failed = False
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
            failed = True
            await self.broadcast({"type": "notice", "text": str(exc)})
        except Exception:
            failed = True
            log.exception("Voice input failed")
            await self.broadcast({"type": "notice", "text": "Voice input failed."})
        finally:
            cancelled = self._record_action == "cancel"
            await self._set_recording("off", not (text or failed or cancelled))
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
            "voices": VOICES,
            "can_float": self.window.can_float,
            "can_pin": self.window.can_pin,
            "phone": self.phone.available,
            "version": __version__,
            "update": self.updater.state(),
        }

    def update_settings(self, settings: Settings) -> None:
        settings.save()
        self.settings = settings
        self.agent.settings = settings
        self._start(self._tell_window(self.window.pin, settings.keep_on_top))
        if self.phone.available:
            self._start(self.apply_phone_access())

    def quit(self) -> None:
        self.stop()
        # On a thread that may wait for the window's own
        threading.Timer(0.3, self.window.quit).start()

    async def apply_phone_access(self) -> None:
        await (self.phone.start() if self.settings.phone_access else self.phone.stop())
        self.phone.changed()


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
        settings = service.settings
        if body.voice in VOICES:
            settings = settings.model_copy(update={"voice": body.voice})
        audio = await synthesize(body.text, settings)
        return Response(audio, media_type="audio/mpeg")

    @app.post("/api/update/check", dependencies=private)
    async def check_update():
        await service.updater.check()
        return service.updater.state()

    @app.post("/api/update", dependencies=private)
    async def install_update():
        service.updater.require_update()
        service._start(service.updater.install(service.quit))
        return {"ok": True}

    @app.get("/api/phone", dependencies=private)
    async def phone():
        return service.phone.state()

    @app.post("/api/phone/disconnect", dependencies=private)
    async def disconnect_phones():
        await service.phone.disconnect()
        return {"ok": True}

    @app.post("/api/flyout", dependencies=private)
    async def flyout(body: FlyoutBody):
        await asyncio.to_thread(service.window.set_flyout, body.on)
        return {"ok": True}

    @app.post("/api/flyout/drag", dependencies=private)
    async def drag_flyout():
        await asyncio.to_thread(service.window.drag)
        return {"ok": True}

    @app.get("/api/conversations/{conversation}", dependencies=private)
    async def conversation_items(conversation: int):
        return service.history(conversation)

    @app.delete("/api/conversations/{conversation}", dependencies=private)
    async def delete_conversation(conversation: int):
        if service.busy:
            raise AgentError("Wait for the current task to finish first.")
        service.store.delete_conversation(conversation)
        return {"ok": True}

    @app.get("/api/schedules", dependencies=private)
    async def schedules():
        return service.schedules.all()

    @app.delete("/api/schedules/{identifier}", dependencies=private)
    async def cancel_schedule(identifier: int):
        return {"ok": service.schedules.cancel(identifier)}

    @app.get("/api/memories", dependencies=private)
    async def memories():
        return service.store.recall(limit=500)

    @app.delete("/api/memories/{memory}", dependencies=private)
    async def forget(memory: int):
        return {"ok": service.store.forget(memory)}

    return app


class LocalServer:
    """Runs the service on its own thread, beside the app window."""

    def __init__(self, service: Service, port: int = 0, phone: bool = False) -> None:
        self.service = service
        service.phone.available = phone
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
            background = [
                asyncio.create_task(self.service.run_schedules()),
                asyncio.create_task(
                    self.service.updater.watch(lambda: self.service.settings.check_updates)
                ),
            ]
            if self.service.phone.available:
                await self.service.apply_phone_access()
            try:
                await self._server.serve(sockets=[self._socket])
            finally:
                for task in background:
                    task.cancel()
                await self.service.phone.stop()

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

    def send(self, event: dict[str, Any]) -> None:
        """Send an event to the interface, from any thread."""
        if self.loop is not None and not self.loop.is_closed():
            asyncio.run_coroutine_threadsafe(self.service.broadcast(event), self.loop)

    def close(self) -> None:
        self.stop_task()
        self._server.should_exit = True
        self._thread.join(5)
        self.service.registry.close()
