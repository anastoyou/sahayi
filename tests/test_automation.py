"""Test waiting, scheduled tasks and skills."""

import asyncio
import json
import time
from datetime import datetime, timedelta

import pytest

from sahayi.core import skills
from sahayi.core.permissions import PermissionGate
from sahayi.core.registry import ToolRegistry
from sahayi.core.schedule import ScheduleStore
from sahayi import server as server_module
from sahayi.tools import automation
from tests.test_server import events, request, server, wait_for  # noqa: F401


@pytest.fixture(autouse=True)
def check_often(monkeypatch):
    monkeypatch.setattr(server_module, "SCHEDULE_CHECK_SECONDS", 0.2)


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv("SAHAYI_DATA_DIR", str(tmp_path))
    result = ToolRegistry()
    result.load_package("sahayi.tools")
    yield result
    result.close()


def use(registry, name, /, **arguments):
    gate = PermissionGate(mode="allow_all")
    return asyncio.run(registry.run(name, arguments, gate))


def outputs(monkeypatch, *texts, errors=""):
    waiting = list(texts)

    def powershell(command, timeout):
        text = waiting.pop(0) if len(waiting) > 1 else waiting[0]
        return {"exit_code": 0, "output": text, "errors": errors}

    async def no_wait(_):
        pass

    monkeypatch.setattr(automation, "powershell", powershell)
    monkeypatch.setattr(automation.asyncio, "sleep", no_wait)


def test_wait_with_real_powershell(registry, tmp_path):
    (tmp_path / "file.txt").write_text("x")
    result = use(registry, "wait_until", check=f"Test-Path '{tmp_path / 'file.txt'}'")
    assert result.ok and result.content["met"]


def test_wait_conditions(registry, monkeypatch):
    outputs(monkeypatch, "False", "False", "46 files True")
    assert use(registry, "wait_until", check="x").content["met"]
    outputs(monkeypatch, "44", "44", "45")
    result = use(registry, "wait_until", check="x", until="changed")
    assert result.content["met"] and result.content["output"] == "45"
    outputs(monkeypatch, "False")
    result = use(registry, "wait_until", check="x", max_minutes=0.001)
    assert result.ok and not result.content["met"]
    outputs(monkeypatch, "", errors="no such command")
    result = use(registry, "wait_until", check="x")
    assert not result.ok and "no such command" in result.content


def test_long_sleeps_are_refused(registry):
    for command in ("Start-Sleep -Seconds 105; Get-Date", "sleep 60", "start-sleep -s 30"):
        result = use(registry, "run_powershell", command=command)
        assert not result.ok and "wait_until" in result.content
    result = use(registry, "run_powershell", command="Start-Sleep -Milliseconds 100; 'ok'")
    assert result.ok and "ok" in result.content["output"]


def test_schedule_runs_once_and_repeats(tmp_path):
    store = ScheduleStore(tmp_path / "memory.db")
    now = datetime.now().replace(microsecond=0)
    with pytest.raises(ValueError, match="passed"):
        store.add("old", now - timedelta(minutes=1))
    store.add("once", now + timedelta(minutes=1))
    store.add("daily", now + timedelta(minutes=2), "daily")
    assert store.take_due(now) is None
    later = now + timedelta(minutes=3)
    first, second = store.take_due(later), store.take_due(later)
    assert (first["task"], second["task"]) == ("once", "daily")
    assert not first["late"] and store.take_due(later) is None
    assert [row["due"] for row in store.all()] == [
        (now + timedelta(days=1, minutes=2)).isoformat()
    ]
    missed = store.take_due(now + timedelta(days=3))
    assert missed["late"]
    assert datetime.fromisoformat(store.all()[0]["due"]) > now + timedelta(days=3)


def test_schedule_tools(registry):
    when = (datetime.now() + timedelta(hours=1)).isoformat()
    assert use(registry, "schedule_task", task="Say hello", first_time=when).ok
    rows = use(registry, "list_scheduled_tasks").content
    assert rows[0]["task"] == "Say hello"
    assert use(registry, "cancel_scheduled_task", scheduled_task=rows[0]["id"]).ok
    assert not use(registry, "cancel_scheduled_task", scheduled_task=99).ok
    assert not use(registry, "schedule_task", task="x", first_time="2020-01-01T00:00").ok


def make_due(server, task, ago):  # noqa: F811
    store = server.service.schedules
    identifier = store.add(task, datetime.now() + timedelta(hours=1))
    with store._connect() as db:
        due = (datetime.now() - ago).isoformat(timespec="seconds")
        db.execute("UPDATE schedules SET due = ? WHERE id = ?", (due, identifier))


def test_server_starts_due_tasks_but_not_missed_ones(server):  # noqa: F811
    with events(server) as socket:
        make_due(server, "hello there", timedelta(seconds=1))
        assert wait_for(socket, "user")["text"] == "hello there"
        wait_for(socket, "idle")
        make_due(server, "shut down the PC", timedelta(hours=8))
        notice = wait_for(socket, "notice")
        while "Missed" not in notice["text"]:
            notice = wait_for(socket, "notice")
    state = json.loads(request(server, "GET", "/api/state")[1])
    chat = next(c for c in state["conversations"] if c["title"].startswith("Missed"))
    path = f"/api/conversations/{chat['id']}"
    items = json.loads(request(server, "GET", path)[1])
    assert [item["type"] for item in items] == ["user", "reply"]
    assert json.loads(request(server, "GET", "/api/schedules")[1]) == []


def test_stop_ends_a_long_wait(registry):
    async def scenario():
        from sahayi.core.agent import Agent, Stopped
        from sahayi.core.config import Settings
        from sahayi.core.memory import MemoryStore

        agent = Agent(registry, MemoryStore(), Settings())
        gate = PermissionGate(mode="allow_all")
        work = agent._or_stop(registry.run("wait_until", {"check": "'False'"}, gate))
        task = asyncio.create_task(work)
        await asyncio.sleep(3)
        started = time.monotonic()
        agent.stop()
        with pytest.raises(Stopped):
            await task
        return time.monotonic() - started

    assert asyncio.run(scenario()) < 1


def test_skills(registry, tmp_path):
    assert skills.prompt() == ""
    saved = use(
        registry, "save_skill", name="send-report",
        description="Send the weekly\nreport", instructions="1. Open Excel",
    )
    assert saved.ok
    assert "- send-report: Send the weekly report" in skills.prompt()
    assert "Open Excel" not in skills.prompt()
    assert use(registry, "read_skill", name="send-report").content == "1. Open Excel"
    assert not use(registry, "read_skill", name="../secrets").ok
    bad = use(registry, "save_skill", name="../x", description="d", instructions="i")
    assert not bad.ok and not (tmp_path / "x").exists()
    broken = tmp_path / "skills" / "broken" / "SKILL.md"
    broken.parent.mkdir()
    broken.write_text("no header")
    assert list(skills.load()) == ["send-report"]
