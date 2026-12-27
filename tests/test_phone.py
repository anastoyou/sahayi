"""Test the phone's server without a tunnel."""

import asyncio
import io
import json
import urllib.error
import urllib.request
import wave

import pytest
from fastapi import HTTPException
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from sahayi import phone as phone_module
from tests.test_server import request, server, wait_for  # noqa: F401


class Events:
    """Live events. The first message is the token."""

    def __init__(self, port, token):
        self._connection = connect(f"ws://127.0.0.1:{port}/ws")
        self._token = token

    def __enter__(self):
        socket = self._connection.__enter__()
        socket.send(self._token)
        return socket

    def __exit__(self, *details):
        return self._connection.__exit__(*details)


class Phone:
    """What the phone app does, on the phone's own port."""

    def __init__(self, service, port, token=""):
        self.service, self.port, self.token = service, port, token

    def ask(self, method, path, body=None, **headers):
        return request(self, method, path, body, {"X-Sahayi-Token": self.token, **headers})

    def events(self, token=None):
        return Events(self.port, self.token if token is None else token)


def on_loop(server, work):  # noqa: F811
    return asyncio.run_coroutine_threadsafe(work, server.loop).result(10)


@pytest.fixture
def phone(server):  # noqa: F811
    link = server.service.phone
    on_loop(server, link.start(tunnel=False))
    yield Phone(server.service, link.port)
    on_loop(server, link.stop())


def pair(phone):
    code = phone.service.phone._code
    status, data = phone.ask("POST", "/api/pair", {"code": code})
    assert status == 200
    phone.token = json.loads(data)["token"]
    return code


def test_strangers_are_refused(phone, server):  # noqa: F811
    assert phone.ask("GET", "/")[0] == 200
    assert phone.ask("POST", "/api/pair", {"code": "guess"})[0] == 401
    for token in ("", "wrong", server.service.token):
        phone.token = token
        for method, path, body in (
            ("GET", "/api/state", None),
            ("GET", "/api/screen", None),
            ("POST", "/api/chat", {"text": "hi"}),
            ("POST", "/api/input", {"kind": "keys", "text": "enter"}),
            ("POST", "/api/approval", {"id": "x", "approved": True}),
        ):
            assert phone.ask(method, path, body)[0] == 401
        with phone.events() as socket, pytest.raises(ConnectionClosed):
            socket.recv(timeout=5)
    assert phone.ask("GET", "/", Host="evil.test")[0] == 400


def test_desktop_only_features_are_not_on_the_phone_port(phone):
    pair(phone)
    for path in ("/api/settings", "/api/keys/openai", "/api/phone", "/api/memories"):
        assert phone.ask("GET", path)[0] == 404
    assert phone.ask("GET", "/web/..%2Fphone.py")[0] == 404
    assert phone.ask("GET", "/web/app.js")[0] == 404


def test_a_code_works_once_and_access_can_be_withdrawn(phone, server):  # noqa: F811
    code = pair(phone)
    assert phone.ask("POST", "/api/pair", {"code": code})[0] == 401
    assert phone.ask("GET", "/api/state")[0] == 200
    # A phone's access does not open the desktop interface.
    headers = {"X-Sahayi-Token": phone.token}
    assert request(server, "GET", "/api/state", headers=headers)[0] == 401
    with phone.events() as socket:
        wait_for(socket, "status")
        assert server.service.phone.state()["connected"] == 1
        assert request(server, "POST", "/api/phone/disconnect")[0] == 200
        with pytest.raises(ConnectionClosed):
            while True:
                socket.recv(timeout=5)
    assert phone.ask("GET", "/api/state")[0] == 401


def test_chat_and_approval_from_the_phone(phone):
    pair(phone)
    with phone.events() as socket:
        status, data = phone.ask("POST", "/api/chat", {"text": "ask for permission"})
        assert status == 200
        assert wait_for(socket, "user")["from_phone"] is True
        question = wait_for(socket, "approval")
        phone.ask("POST", "/api/approval", {"id": question["id"], "approved": True})
        assert wait_for(socket, "tool_end")["ok"]
        wait_for(socket, "idle")
    chat = json.loads(data)["conversation"]
    items = json.loads(phone.ask("GET", f"/api/conversations/{chat}")[1])
    assert [item["type"] for item in items] == ["user", "tool", "reply"]


def test_voice_from_the_phone(phone, monkeypatch):
    async def heard(wav, settings):
        with wave.open(io.BytesIO(wav)) as file:
            return ("hello" if file.getnframes() else ""), "[note]"

    monkeypatch.setattr(phone_module, "transcribe", heard)
    pair(phone)
    def send(data):
        call = urllib.request.Request(
            f"http://127.0.0.1:{phone.port}/api/voice", data=data,
            headers={"X-Sahayi-Token": phone.token, "Content-Type": "audio/wav"},
        )
        try:
            return urllib.request.urlopen(call, timeout=10).status
        except urllib.error.HTTPError as exc:
            return exc.code

    def recording(frames):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(16000)
            file.writeframes(b"\0\0" * frames)
        return buffer.getvalue()

    assert send(b"not sound") == 400
    assert send(recording(0)) == 409
    with phone.events() as socket:
        assert send(recording(100)) == 200
        assert wait_for(socket, "user")["text"] == "hello"
        wait_for(socket, "idle")


def test_screen_and_input(phone, monkeypatch):
    pair(phone)
    status, picture = phone.ask("GET", "/api/screen")
    assert status == 200 and picture.startswith(b"\xff\xd8")
    done = []
    monkeypatch.setattr(phone_module, "do_input", done.append)
    body = {"kind": "click", "x": 0.5, "y": 0.25}
    assert phone.ask("POST", "/api/input", body)[0] == 200
    assert (done[0].x, done[0].y) == (0.5, 0.25)
    assert phone.ask("POST", "/api/input", {"kind": "click", "x": 2})[0] == 422


def test_unchanged_screen_is_not_sent_again(monkeypatch):
    picture, mark, count = phone_module.capture_screen(1, "")
    assert picture and mark.startswith("1-") and count >= 1
    assert phone_module.capture_screen(99, "")[1].startswith(f"{count}-")


def test_qr_holds_the_address_and_changes_after_use(phone):
    link = phone.service.phone
    assert link.state()["qr"] == []
    link.address = "https://some-words.trycloudflare.com"
    first = link.state()["qr"]
    assert len(first) == len(first[0]) > 20
    pair(phone)
    assert link.state()["qr"] != first
    with pytest.raises(HTTPException):
        link.pair("")


def test_tunnel_output_is_understood():
    line = "INF |  https://some-words-here.trycloudflare.com    |"
    assert phone_module.ADDRESS.search(line)[0] == "https://some-words-here.trycloudflare.com"
