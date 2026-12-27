"""Control this PC from a phone, through a temporary Cloudflare address.

The phone gets its own small server on a second port, so the desktop interface and its
settings are never reachable from outside. A quick tunnel needs no account, domain or
shared Wi-Fi. Its address is new at every start and reaches the phone in a QR code, with a
code that works once. After that the phone uses a token that lasts until Sahayi closes.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import secrets
import shutil
import socket
import subprocess
import threading
import wave
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
import segno
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .core.config import data_dir
from .core.errors import AgentError
from .core.registry import ToolError
from .core.voice import synthesize, transcribe

if TYPE_CHECKING:
    from .server import Service

log = logging.getLogger(__name__)

WEB = Path(__file__).with_name("web")
WEB_FILES = {
    "phone.css": "text/css; charset=utf-8",
    "phone.js": "text/javascript; charset=utf-8",
    "common.js": "text/javascript; charset=utf-8",
    "icon.ico": "image/x-icon",
}
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' blob:; media-src blob:; "
        "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
DOWNLOAD = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/"
    "cloudflared-windows-amd64.exe"
)
ADDRESS = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CONNECTED = "Registered tunnel connection"
DNS_CHECK = "https://1.1.1.1/dns-query"
RETRY_SECONDS = 10
MAX_VOICE_BYTES = 8_000_000
SCREEN_SIDE = 1440
SCREEN_QUALITY = 55
Fraction = Field(default=0, ge=0, le=1)


class PairBody(BaseModel):
    code: str = Field(max_length=200)


class ChatBody(BaseModel):
    text: str = Field(min_length=1, max_length=50_000)
    conversation: int | None = None


class ApprovalBody(BaseModel):
    id: str
    approved: bool


class SpeakBody(BaseModel):
    text: str = Field(max_length=20_000)


class InputBody(BaseModel):
    kind: Literal["click", "double", "right", "scroll", "text", "keys"]
    x: float = Fraction
    y: float = Fraction
    monitor: int = Field(default=1, ge=1, le=16)
    notches: int = Field(default=0, ge=-20, le=20)
    text: str = Field(default="", max_length=5_000)


def _find_program() -> str:
    """cloudflared, downloaded from Cloudflare's own releases if it is missing."""
    installed = shutil.which("cloudflared")
    if installed:
        return installed
    path = data_dir() / "cloudflared.exe"
    if not path.exists():
        log.info("Downloading cloudflared")
        part = path.with_suffix(".part")
        with httpx.stream("GET", DOWNLOAD, follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with part.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        part.replace(path)
    return str(path)


def _end_with_this_app(process: subprocess.Popen) -> Any:
    """Windows ends the tunnel when Sahayi ends, even if Sahayi crashes."""
    import win32job

    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, kind)
    limits["BasicLimitInformation"]["LimitFlags"] |= (
        win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    win32job.SetInformationJobObject(job, kind, limits)
    win32job.AssignProcessToJobObject(job, int(process._handle))
    return job  # The limit applies while this handle is open


def _wait_for_dns(host: str, stopped: threading.Event) -> None:
    """A phone that asks too early would remember that the address does not exist."""
    query = {"name": host, "type": "A"}
    for _ in range(20):
        try:
            answer = httpx.get(
                DNS_CHECK, params=query, headers={"accept": "application/dns-json"},
                timeout=5,
            ).json()
            if answer.get("Answer"):
                return
        except (httpx.HTTPError, ValueError):
            pass
        if stopped.wait(1.5):
            return


class Tunnel:
    """Keeps cloudflared running on its own thread and reports each new address."""

    def __init__(self, port: int, report: Callable[[str, str], None]) -> None:
        self._port = port
        self._report = report  # Called with an address, or with "" and a problem
        self._stopped = threading.Event()
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        if self._process is not None:
            self._process.kill()

    def _run(self) -> None:
        while not self._stopped.is_set():
            problem = "The connection to Cloudflare ended. Trying again…"
            try:
                self._serve(_find_program())
            except (OSError, httpx.HTTPError) as exc:
                log.warning("The phone tunnel could not start: %s", exc)
                problem = "Could not reach Cloudflare. Check the internet connection."
            if self._stopped.is_set():
                return
            self._report("", problem)
            self._stopped.wait(RETRY_SECONDS)

    def _serve(self, program: str) -> None:
        # Settings for the user's own tunnels would stop a quick tunnel from working.
        settings = data_dir() / "phone-tunnel.yml"
        settings.write_text("", encoding="utf-8")
        self._process = process = subprocess.Popen(
            [
                program, "tunnel", "--config", str(settings), "--no-autoupdate",
                "--url", f"http://127.0.0.1:{self._port}",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        job = _end_with_this_app(process)
        address = ""
        try:
            if self._stopped.is_set():
                return
            for line in process.stderr:
                found = ADDRESS.search(line)
                if found and not address and "api.trycloudflare.com" not in line:
                    address = found[0]
                if address and CONNECTED in line:
                    _wait_for_dns(address.removeprefix("https://"), self._stopped)
                    self._report(address, "")
                    break
            for _ in process.stderr:  # Keep reading, or cloudflared would block
                pass
        finally:
            process.kill()
            process.wait()
            job.Close()


class PhoneLink:
    """The phone's server, tunnel and permissions. Used from the event loop thread."""

    def __init__(self, service: Service) -> None:
        self.service = service
        self.available = False  # True in the desktop app
        self.address = ""
        self.problem = ""
        self.port = 0
        self._code = ""
        self._tokens: set[str] = set()
        self._sockets: set[WebSocket] = set()
        self._server: uvicorn.Server | None = None
        self._serving: asyncio.Task | None = None
        self._tunnel: Tunnel | None = None

    # Starting and stopping

    async def start(self, tunnel: bool = True) -> None:
        if self._server is not None:
            return
        self._new_code()
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        self.port = listener.getsockname()[1]
        self._server = uvicorn.Server(
            uvicorn.Config(
                create_phone_app(self),
                log_config=None,
                access_log=False,
                timeout_graceful_shutdown=1,
                ws_max_size=65_536,
            )
        )
        self._serving = asyncio.create_task(self._server.serve(sockets=[listener]))
        if tunnel:
            loop = asyncio.get_running_loop()

            def report(address: str, problem: str) -> None:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(self._set_address, current, address, problem)

            self._tunnel = current = Tunnel(self.port, report)
            current.start()

    async def stop(self) -> None:
        if self._server is None:
            return
        if self._tunnel is not None:
            self._tunnel.stop()
        await self.disconnect()
        self._server.should_exit = True
        await self._serving
        self._server = self._serving = self._tunnel = None
        self.address = self.problem = ""

    def _set_address(self, tunnel: Tunnel, address: str, problem: str) -> None:
        if tunnel is not self._tunnel:
            return  # A late report from a tunnel that was turned off
        self.address, self.problem = address, problem
        self.changed()

    def changed(self) -> None:
        """Tell the desktop interface to fetch the new state. Phones ignore this."""
        self.service._start(self.service.broadcast({"type": "phone"}))

    # Permissions

    def _new_code(self) -> None:
        self._code = secrets.token_urlsafe(24)

    def pair(self, code: str) -> str:
        if not secrets.compare_digest(code.encode(), self._code.encode()):
            raise HTTPException(401, "This QR code was already used. Scan the new one.")
        self._new_code()
        token = secrets.token_urlsafe(32)
        self._tokens.add(token)
        log.info("A phone was connected")
        self.changed()
        return token

    def allows(self, token: str) -> bool:
        given = token.encode()
        return any(secrets.compare_digest(given, known.encode()) for known in self._tokens)

    async def disconnect(self) -> None:
        """Withdraw access from every phone."""
        self._tokens.clear()
        self._new_code()
        for connection in list(self._sockets):
            try:
                await connection.close(4001)
            except RuntimeError:
                pass
        self.changed()

    async def connect(self, connection: WebSocket) -> None:
        """The first message must be the token, which keeps it out of addresses."""
        await connection.accept()
        try:
            token = await asyncio.wait_for(connection.receive_text(), 10)
        except (asyncio.TimeoutError, KeyError, RuntimeError):
            token = ""
        if not self.allows(token):
            await connection.close(4001)
            return
        self._sockets.add(connection)
        self.changed()
        try:
            await self.service.listen_to(connection)
        finally:
            self._sockets.discard(connection)
            self.changed()

    # For the desktop interface

    def state(self) -> dict[str, Any]:
        rows: list[str] = []
        if self.address:
            code = segno.make(f"{self.address}/#{self._code}", error="m", micro=False)
            rows = ["".join(map(str, row)) for row in code.matrix]
        return {
            "on": self._server is not None,
            "problem": self.problem,
            "qr": rows,
            "paired": len(self._tokens),
            "connected": len(self._sockets),
        }


# Screen and input


def capture_screen(monitor: int, known: str) -> tuple[bytes, str, int]:
    """A picture of a monitor, its fingerprint and the number of monitors.

    The picture is empty when it matches the fingerprint the phone already has.
    """
    import mss
    from PIL import Image

    with mss.MSS() as capture:
        count = len(capture.monitors) - 1
        shot = capture.grab(capture.monitors[min(monitor, count)])
    mark = f"{min(monitor, count)}-{zlib.crc32(shot.rgb):08x}"
    if mark == known:
        return b"", mark, count
    image = Image.frombytes("RGB", shot.size, shot.rgb)
    image.thumbnail((SCREEN_SIDE, SCREEN_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=SCREEN_QUALITY)
    return buffer.getvalue(), mark, count


def do_input(body: InputBody) -> None:
    """Mouse and keyboard, used directly by the person holding the phone."""
    import mss
    import win32api

    from .core import native
    from .tools import input as input_tools

    if body.kind == "text":
        native.send_text(body.text)
        return
    if body.kind == "keys":
        input_tools.send_keys(body.text)
        return
    with mss.MSS() as capture:
        area = capture.monitors[min(body.monitor, len(capture.monitors) - 1)]
    x = area["left"] + round(body.x * (area["width"] - 1))
    y = area["top"] + round(body.y * (area["height"] - 1))
    if body.kind == "scroll":
        native.step_aside(x, y)
        win32api.SetCursorPos((x, y))
        input_tools.turn_wheel(body.notches)
        return
    button = "right" if body.kind == "right" else "left"
    input_tools.click_at(x, y, button, 2 if body.kind == "double" else 1)


# Server


def create_phone_app(phone: PhoneLink) -> FastAPI:
    service = phone.service
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "*.trycloudflare.com"]
    )

    async def authorise(x_sahayi_token: str = Header("")) -> None:
        if not phone.allows(x_sahayi_token):
            raise HTTPException(401, "Scan the QR code on the PC again.")

    @app.middleware("http")
    async def add_headers(request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.exception_handler(AgentError)
    @app.exception_handler(ToolError)
    async def expected_error(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/")
    async def index():
        return FileResponse(WEB / "phone.html", media_type="text/html; charset=utf-8")

    @app.get("/web/{name}")
    async def web_file(name: str):
        if name not in WEB_FILES:
            raise HTTPException(404, "Not found")
        return FileResponse(WEB / name, media_type=WEB_FILES[name])

    @app.post("/api/pair")
    async def pair(body: PairBody):
        return {"token": phone.pair(body.code)}

    @app.websocket("/ws")
    async def events(websocket: WebSocket):
        await phone.connect(websocket)

    private = [Depends(authorise)]

    @app.get("/api/state", dependencies=private)
    async def state():
        return {"conversations": service.store.conversations()[:50]}

    @app.get("/api/conversations/{conversation}", dependencies=private)
    async def items(conversation: int):
        return service.history(conversation)

    @app.post("/api/chat", dependencies=private)
    async def chat(body: ChatBody):
        chat = service.start_chat(body.text, body.conversation, from_phone=True)
        return {"conversation": chat}

    @app.post("/api/stop", dependencies=private)
    async def stop():
        service.stop()
        return {"ok": True}

    @app.post("/api/approval", dependencies=private)
    async def approval(body: ApprovalBody):
        return {"ok": service.answer(body.id, body.approved)}

    @app.post("/api/voice", dependencies=private)
    async def voice(request: Request, conversation: int | None = None):
        """A WAV recording from the phone's microphone."""
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_VOICE_BYTES:
                raise HTTPException(413, "That recording is too long.")
        try:
            with wave.open(io.BytesIO(data)) as file:
                file.getnframes()
        except (wave.Error, EOFError) as exc:
            raise HTTPException(400, "The recording could not be read.") from exc
        text, note = await transcribe(bytes(data), service.settings)
        if not text:
            raise AgentError("I did not hear any words.")
        chat = service.start_chat(text, conversation, note, from_phone=True)
        return {"conversation": chat}

    @app.post("/api/speak", dependencies=private)
    async def speak(body: SpeakBody):
        audio = await synthesize(body.text, service.settings)
        return Response(audio, media_type="audio/mpeg")

    @app.get("/api/screen", dependencies=private)
    async def screen(monitor: int = 1, known: str = ""):
        try:
            picture, mark, count = await asyncio.to_thread(
                capture_screen, max(1, monitor), known
            )
        except Exception as exc:
            log.warning("The screen could not be captured: %s", exc)
            raise AgentError("The screen is not available. The PC may be locked.") from exc
        headers = {"X-Screen": mark, "X-Monitors": str(count)}
        if not picture:
            return Response(status_code=204, headers=headers)
        return Response(picture, media_type="image/jpeg", headers=headers)

    @app.post("/api/input", dependencies=private)
    async def use_input(body: InputBody):
        await asyncio.to_thread(do_input, body)
        return {"ok": True}

    return app
