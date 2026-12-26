"""Test the real local server over HTTP and WebSocket, with a stand-in AI."""

import json
import os
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from sahayi.core import native
from sahayi.core.config import Settings
from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError
from sahayi.server import LocalServer, Service
from sahayi.tools import input as input_tools
from tests.try_interface import StandIn


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHAYI_DATA_DIR", str(tmp_path))
    ai = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    threading.Thread(target=ai.serve_forever, daemon=True).start()
    Settings(
        provider="custom",
        model="stand-in",
        permission_mode="ask_sensitive",
        base_url=f"http://127.0.0.1:{ai.server_port}/v1/",
    ).save()
    result = LocalServer(Service())
    result.start()
    yield result
    result.close()
    ai.shutdown()
    ai.server_close()


def request(server, method, path, body=None, headers=None):
    call = urllib.request.Request(
        f"http://127.0.0.1:{server.port}{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Sahayi-Token": server.service.token,
            **(headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(call, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def events(server, token=None):
    token = server.service.token if token is None else token
    return connect(f"ws://127.0.0.1:{server.port}/ws?token={token}")


def wait_for(socket, kind):
    while True:
        event = json.loads(socket.recv(timeout=20))
        if event["type"] == kind:
            return event


def test_strangers_are_refused(server):
    assert request(server, "GET", "/")[0] == 200
    bad = {"X-Sahayi-Token": "wrong"}
    assert request(server, "GET", "/api/state", headers=bad)[0] == 401
    assert request(server, "GET", "/api/state", headers={"Host": "evil.test"})[0] == 400
    assert request(server, "GET", "/web/..%2Fserver.py")[0] == 404
    with pytest.raises(InvalidStatus):
        events(server, "wrong")


@pytest.mark.parametrize("approved", [True, False])
def test_chat_with_approval(server, approved):
    with events(server) as socket:
        body = {"text": "ask for permission"}
        status, data = request(server, "POST", "/api/chat", body)
        assert status == 200
        question = wait_for(socket, "approval")
        assert question["tool"] == "run_powershell"
        assert request(server, "POST", "/api/chat", body)[0] == 409
        answer = {"id": question["id"], "approved": approved}
        request(server, "POST", "/api/approval", answer)
        assert wait_for(socket, "tool_end")["ok"] is approved
        wait_for(socket, "idle")
    chat = json.loads(data)["conversation"]
    items = json.loads(request(server, "GET", f"/api/conversations/{chat}")[1])
    assert [item["type"] for item in items] == ["user", "tool", "reply"]


def test_stop_withdraws_the_question(server):
    with events(server) as socket:
        request(server, "POST", "/api/chat", {"text": "ask for permission"})
        wait_for(socket, "approval")
        server.stop_task()
        wait_for(socket, "approval_done")
        assert "Stopped" in wait_for(socket, "reply")["text"]


def test_settings_are_checked_and_saved(server):
    settings = json.loads(request(server, "GET", "/api/state")[1])["settings"]
    assert request(server, "PUT", "/api/settings", {**settings, "max_steps": 0})[0] == 422
    assert request(server, "PUT", "/api/settings", {**settings, "max_steps": 7})[0] == 200
    assert Settings.load().max_steps == 7
    assert json.loads(request(server, "GET", "/api/models")[1]) == ["stand-in"]


def test_assistant_cannot_operate_its_own_window(monkeypatch):
    monkeypatch.setattr(native, "require_window", lambda handle: handle)
    monkeypatch.setattr(native, "window_process_id", lambda _: os.getpid())
    with pytest.raises(ToolError, match="own window"):
        native.require_other_window(1)
    monkeypatch.setattr(input_tools.win32gui, "GetForegroundWindow", lambda: 1)
    with pytest.raises(ToolError, match="own window"):
        input_tools.press_keys("enter")


def test_shortcuts_check_the_front_window(monkeypatch):
    monkeypatch.setattr(input_tools.win32gui, "GetForegroundWindow", lambda: 1)
    risk = input_tools.press_keys.__sahayi_tool__.risk_for
    for is_terminal, expected in ((True, Risk.SENSITIVE), (False, Risk.CHANGE)):
        monkeypatch.setattr(native, "runs_commands", lambda _, r=is_terminal: r)
        assert risk({"keys": "enter", "window": 0}) == expected