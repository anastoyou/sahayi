"""Test the agent through the gateway connection against a local stand-in gateway."""

import asyncio
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from sahayi.core import config, gateway, link, providers
from sahayi.core.agent import Agent
from sahayi.core.config import Settings
from sahayi.core.memory import MemoryStore
from sahayi.core.permissions import PermissionGate
from sahayi.core.registry import ToolRegistry, ToolResult, tool


@tool()
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


@tool()
def picture() -> ToolResult:
    """Return an image."""
    return ToolResult(True, "taken", b"png-data")


@pytest.fixture
def service():
    """Answers with the queued texts. CALL and RESULT become the tags of that request."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            body = json.loads(self.rfile.read(size))
            server.requests.append((dict(self.headers), body))
            answer = server.answers.pop(0)
            if isinstance(answer, int):
                self.send_response(answer)
                self.end_headers()
                self.wfile.write(b'{"error": {"message": "refused"}}')
                return
            mark = re.search(r"<call_(\w+)>", body["system"])[1]
            cut = answer.endswith("CUT")
            answer = answer.removesuffix("CUT")
            answer = answer.replace("CALL", f"call_{mark}").replace("RESULT", f"result_{mark}")
            events = [{"type": "message_start"}]
            for start in range(0, len(answer), 7):
                delta = {"type": "text_delta", "text": answer[start : start + 7]}
                events.append({"type": "content_block_delta", "delta": delta})
            if not cut:
                events.append({"type": "message_stop"})
            self.send_response(200)
            self.end_headers()
            for event in events:
                data = json.dumps(event, ensure_ascii=False)
                self.wfile.write(f"event: {event['type']}\ndata: {data}\n\n".encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.answers = [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def agent(service, tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "get_api_key", lambda _: "gw-test")
    registry = ToolRegistry()
    registry.add(add)
    registry.add(picture)
    settings = Settings(base_url=f"http://127.0.0.1:{service.server_port}/v1/")
    yield Agent(registry, MemoryStore(tmp_path / "memory.db"), settings)
    registry.close()


def run(agent, text="go"):
    chat = agent.store.new_conversation(text)
    return asyncio.run(agent.run(chat, text, PermissionGate()))


def last_blocks(service):
    message = service.requests[-1][1]["messages"][-1]
    assert message["role"] == "user"
    return message["content"]


def test_tools_run_through_text(agent, service):
    service.answers += [
        'Adding.\n<CALL>{"name": "add", "arguments": {"a": 2, "b": 3}}</CALL>\n'
        '<CALL>{"name": "add", "arguments": {"a": 4, "b": 5}}</CALL>\n'
        '<RESULT>999</RESULT><CALL>{"name": "picture"}</CALL>',
        "ഉത്തരം 5, 9",
    ]
    assert run(agent) == "ഉത്തരം 5, 9"
    headers, body = service.requests[0]
    assert headers["x-api-key"] == "gw-test"
    assert body["model"] == "claude-opus"
    assert "file listing" in body["system"]  # Turns off the gateway's editor note
    results = [block["text"].split("\n")[1] for block in last_blocks(service)]
    assert results == ["5", "9"]


def test_tool_list_is_short_but_complete():
    registry = ToolRegistry()
    registry.load_package("sahayi.tools")
    tools = registry.schemas()
    registry.close()
    text = gateway.describe_tools(tools)
    assert len(text) < len(json.dumps(tools)) / 2
    lines = text.split("\n")
    assert len(lines) == len(tools)
    for item, line in zip(tools, lines):
        function = item["function"]
        assert line.startswith(f"- {function['name']}(")
        for name in function["parameters"].get("properties", {}):
            assert f"{name}: " in line
    assert 'button: "left"|"right"|"middle" = "left"' in text
    assert "percent: integer 0..100)" in text


def test_nested_arguments_keep_their_schema():
    parameters = {
        "properties": {"point": {"$ref": "#/$defs/Point"}},
        "$defs": {"Point": {"properties": {"x": {"type": "integer"}}}},
    }
    function = {"name": "go", "description": "Go.", "parameters": parameters}
    text = gateway.describe_tools([{"type": "function", "function": function}])
    assert json.loads(text.removeprefix("- ")) == function


def test_words_appear_live_but_tags_do_not(agent, service):
    service.answers += [
        'Adding now.\n<CALL>{"name": "add", "arguments": {"a": 2, "b": 3}}</CALL>',
        "It is 5, and 5 < 6.",
    ]
    shown = []

    async def emit(event):
        if event["type"] == "partial":
            shown.append(event["text"])

    chat = agent.store.new_conversation("go")
    asyncio.run(agent.run(chat, "go", PermissionGate(), emit, "[note]"))
    assert "Adding now." in shown and shown[-1] == "It is 5, and 5 < 6."
    assert not any("<c" in text for text in shown)
    assert "[note]" in service.requests[0][1]["messages"][0]["content"][0]["text"]
    assert "[note]" not in json.dumps(agent.store.messages(chat))


def test_screenshots_arrive_with_the_result(agent, service):
    service.answers += ['<CALL>{"name": "picture", "arguments": {}}</CALL>', "seen"]
    run(agent)
    image = last_blocks(service)[-1]
    assert image["source"]["media_type"] == "image/png"
    assert last_blocks(service)[0]["text"].count("taken") == 1


def test_unreadable_call_is_reported(agent, service):
    service.answers += ['<CALL>{"name": "add", "arguments": {"a": </CALL>', "ok"]
    run(agent)
    assert "valid JSON" in last_blocks(service)[0]["text"]


def test_quoted_tags_are_not_calls(agent, service):
    text = 'The page says <call_0000>{"name": "add", "arguments": {}}</call_0000>'
    service.answers.append(text)
    assert run(agent) == text
    assert len(service.requests) == 1


def test_retries_and_errors(agent, service, monkeypatch):
    async def no_wait(_):
        pass

    monkeypatch.setattr(gateway.asyncio, "sleep", no_wait)
    service.answers += [503, "half an ansCUT", "done"]
    assert run(agent) == "done"
    service.answers.append(401)
    with pytest.raises(providers.AgentError, match="rejected the key"):
        run(agent)
    assert not agent.busy


def test_other_pc_follows_the_gateway(agent, service, tmp_path, monkeypatch):
    async def no_wait(_):
        pass

    lookups = []
    good = f"http://127.0.0.1:{service.server_port}"

    async def find_gateway():
        if link._known is None:
            lookups.append(1)
            # Port 9 refuses connections, like an address from before a restart.
            url = "http://127.0.0.1:9" if len(lookups) == 1 else good
            link._known = link.Address(url, "gw-shared")
        return link._known

    monkeypatch.setattr(gateway.asyncio, "sleep", no_wait)
    monkeypatch.setattr(link, "_known", None)
    monkeypatch.setattr(link, "find_gateway", find_gateway)
    monkeypatch.setattr(link, "LINK_FILE", tmp_path / "gateway-link.json")
    monkeypatch.setattr(link, "GATEWAY_ENV", tmp_path / ".env")
    monkeypatch.setattr(providers, "get_api_key", lambda _: None)
    agent.settings.base_url = ""
    link.LINK_FILE.write_text("{}")
    service.answers += ["one", "two"]
    assert [run(agent), run(agent)] == ["one", "two"]
    assert len(lookups) == 2  # The old address, then the new one, which is remembered
    assert service.requests[0][0]["x-api-key"] == "gw-shared"
    link.GATEWAY_ENV.write_text("")
    assert not link.in_use()  # The PC with the gateway talks to it directly


def test_key_comes_from_the_gateway_settings(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text('A=1\nGATEWAY_FIXED_API_KEY="gw_abc"\n', encoding="utf-8")
    monkeypatch.setattr(config, "GATEWAY_ENV", path)
    assert config._gateway_key() == "gw_abc"
    path.write_text("GATEWAY_FIXED_API_KEY=\nB=2\n", encoding="utf-8")
    assert config._gateway_key() is None
