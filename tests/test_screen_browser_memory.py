import asyncio
import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from sahayi.core.memory import MemoryStore
from sahayi.core.permissions import PermissionGate, Risk
from sahayi.core.registry import ToolRegistry

PAGE = """<!doctype html><meta charset="utf-8"><title>Sample</title>
<label>Name <input id="name"></label>
<input type="password" aria-label="Password" value="hidden-value">
<button onclick="document.querySelector('p').innerText =
  'നമസ്കാരം ' + document.querySelector('#name').value">Greet</button>
<button>Delete account</button><p></p>
<a href="/second" target="_blank">Second</a>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE if self.path == "/" else "<title>Second page</title>Hello"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *_):
        pass


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHAYI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SAHAYI_HEADLESS", "1")
    result = ToolRegistry()
    result.load_package("sahayi.tools")
    yield result
    asyncio.run(result.run("browser_close", {}, PermissionGate()))
    result.close()


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


def call(registry, name, **arguments):
    result = asyncio.run(registry.run(name, arguments, PermissionGate()))
    assert result.ok, result.content
    return result


def test_screenshot(registry):
    result = call(registry, "look_at_screen")
    image = Image.open(io.BytesIO(result.image_png))
    assert image.format == "PNG"
    assert 0 < max(image.size) <= 1600


def test_browser(registry, site):
    page = call(registry, "browser_open", url=site).content
    refs = {row["label"]: row["ref"] for row in page["elements"]}
    assert "hidden-value" not in str(page)

    def risk(name, **arguments):
        return registry.get(name).risk_for(arguments)

    assert risk("browser_click", ref=refs["Delete account"]) == Risk.SENSITIVE
    assert (
        risk("browser_type", ref=refs["Password"], text="x", submit=False)
        == Risk.SENSITIVE
    )

    call(registry, "browser_type", ref=refs["Name"], text="അനു")
    page = call(registry, "browser_click", ref=refs["Greet"]).content
    assert "നമസ്കാരം അനു" in page["text"]
    assert call(registry, "browser_screenshot").image_png

    page = call(registry, "browser_click", ref=refs["Second"]).content
    assert page["title"] == "Second page"
    assert len(call(registry, "browser_tabs").content) == 2


def test_browser_blocks_local_files(registry):
    result = asyncio.run(
        registry.run("browser_open", {"url": "file:///C:/"}, PermissionGate())
    )
    assert not result.ok


def test_memory(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    first = store.remember("Favourite editor is Notepad")
    store.remember("ഇഷ്ടപ്പെട്ട ഭാഷ മലയാളം")
    assert store.remember("Favourite editor is Notepad") == first
    assert store.recall("editor")[0]["id"] == first
    assert "മലയാളം" in store.recall("മലയാളം")[0]["text"]
    assert store.forget(first) and not store.recall("editor")


def test_conversation_history(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    chat = store.new_conversation("ആദ്യ ചാറ്റ്")
    message = {"role": "user", "content": "ഹലോ, open Notepad"}
    store.add_message(chat, message)
    assert MemoryStore(store.path).messages(chat) == [message]
    store.delete_conversation(chat)
    assert store.messages(chat) == [] and store.conversations() == []