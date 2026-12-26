import asyncio
import time
import uuid

import pytest

from sahayi.core import config
from sahayi.core.permissions import PermissionGate, Risk
from sahayi.core.registry import ToolError, ToolRegistry, tool


@tool()
def add(a: int, b: int = 2) -> int:
    """Add two numbers."""
    return a + b


@tool(risk=Risk.SENSITIVE)
def erase() -> str:
    """Pretend to erase something."""
    return "erased"


@tool()
def fail() -> None:
    """Always fail."""
    raise ToolError("window not found")


@tool(timeout=0.1)
def hang() -> None:
    """Take too long."""
    time.sleep(0.5)


@pytest.fixture
def registry():
    result = ToolRegistry()
    for function in (add, erase, fail, hang):
        result.add(function)
    yield result
    result.close()


def run(registry, name, arguments=None, gate=None):
    return asyncio.run(registry.run(name, arguments or {}, gate or PermissionGate()))


def test_runs_tool_and_builds_schema(registry):
    assert run(registry, "add", {"a": 1}).content == 3
    schema = registry.get("add").schema()["function"]
    assert schema["parameters"]["required"] == ["a"]


def test_bad_calls_are_reported(registry):
    assert not run(registry, "add", {"a": "x"}).ok
    assert not run(registry, "add", {"a": 1, "extra": 1}).ok
    assert not run(registry, "missing").ok
    assert run(registry, "fail").content == "window not found"


def test_sensitive_tool_needs_approval(registry):
    async def approve(_):
        return True

    assert not run(registry, "erase").ok
    assert run(registry, "erase", gate=PermissionGate(approve)).content == "erased"


def test_ask_changes_mode():
    assert not PermissionGate().needs_approval(Risk.CHANGE)
    assert PermissionGate(mode="ask_changes").needs_approval(Risk.CHANGE)


def test_full_control_never_asks(registry):
    gate = PermissionGate(mode="allow_all")
    assert run(registry, "erase", gate=gate).content == "erased"


def test_recovers_after_timeout(registry):
    assert not run(registry, "hang").ok
    assert run(registry, "add", {"a": 1}).ok


def test_emergency_stop(registry):
    registry.stop_event.set()
    assert not run(registry, "add", {"a": 1}).ok


def test_broken_plugin_does_not_block_others(tmp_path):
    (tmp_path / "broken.py").write_text("raise RuntimeError('bad')", encoding="utf-8")
    (tmp_path / "good.py").write_text(
        "from sahayi.core.registry import tool\n\n"
        "@tool()\ndef greet(name: str) -> str:\n"
        '    """Greet in Malayalam."""\n'
        "    return 'നമസ്കാരം ' + name\n",
        encoding="utf-8",
    )
    registry = ToolRegistry()
    assert list(registry.load_plugins(tmp_path)) == ["broken.py"]
    assert run(registry, "greet", {"name": "Anu"}).content == "നമസ്കാരം Anu"
    registry.close()


def test_settings_round_trip(tmp_path):
    path = tmp_path / "settings.json"
    config.Settings(provider="ollama", max_steps=5).save(path)
    assert config.Settings.load(path).provider == "ollama"
    path.write_text("not json", encoding="utf-8")
    assert config.Settings.load(path) == config.Settings()


def test_api_key_round_trip():
    provider = f"test-{uuid.uuid4().hex}"
    try:
        config.set_api_key(provider, "secret-value")
        assert config.get_api_key(provider) == "secret-value"
    finally:
        config.delete_api_key(provider)
    assert config.get_api_key(provider) is None