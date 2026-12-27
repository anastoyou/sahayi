"""Run the tools against real Windows features, using only temporary items."""

import asyncio
import re
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from sahayi.core.permissions import PermissionGate, Risk
from sahayi.core.registry import ToolRegistry


@pytest.fixture(scope="module")
def registry():
    result = ToolRegistry()
    result.load_package("sahayi.tools")
    yield result
    result.close()


def call(registry, name, **arguments):
    result = asyncio.run(registry.run(name, arguments, PermissionGate()))
    assert result.ok, result.content
    return result.content


@pytest.fixture
def sample(registry):
    title = f"Sahayi test {uuid.uuid4().hex[:8]}"
    script = Path(__file__).with_name("sample_window.ps1")
    process = subprocess.Popen(
        ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
         "-File", str(script), title],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            for row in call(registry, "list_windows").splitlines():
                if f'"{title}"' in row:
                    yield int(row.split()[0]), process
                    return
            time.sleep(0.2)
        pytest.fail("The sample window did not open")
    finally:
        process.kill()
        process.wait()


def element(registry, window, search):
    text = call(registry, "inspect_window", window=window, search=search)
    found = re.match(r'(\d+) \w+ "(.*?)".* -?\d+,-?\d+', text)
    assert found, f"{search} was not found: {text}"
    return int(found[1]), found[2]


def test_controls_a_real_window(registry, sample):
    window, process = sample
    box = element(registry, window, "SampleBox")[0]
    call(registry, "set_element_text", element=box, text="Hello ")
    call(registry, "press_keys", keys="end", window=window)
    call(registry, "type_text", window=window, text="നമസ്കാരം")
    time.sleep(0.3)
    assert call(registry, "read_element", element=box) == "Hello നമസ്കാരം"

    button = element(registry, window, "SampleButton")[0]
    call(registry, "click_element", element=button)
    time.sleep(0.3)
    assert element(registry, window, "SampleButton")[1] == "Applied"

    call(registry, "close_window", window=window)
    process.wait(5)


def test_files(registry, tmp_path):
    file = tmp_path / "കുറിപ്പ്.txt"
    call(registry, "write_text_file", path=str(file), text="മലയാളം")
    assert call(registry, "read_text_file", path=str(file))["text"] == "മലയാളം"
    call(registry, "copy_item", source=str(file), destination=str(tmp_path / "b.txt"))
    call(
        registry,
        "move_item",
        source=str(tmp_path / "b.txt"),
        destination=str(tmp_path / "sub" / "c.txt"),
    )
    found = call(registry, "find_files", folder=str(tmp_path), name_contains="c.txt")
    assert len(found["results"]) == 1


def test_risky_actions_need_approval(registry, tmp_path):
    file = tmp_path / "keep.txt"
    file.write_text("keep", encoding="utf-8")
    for name, arguments in (
        ("delete_item", {"path": str(file)}),
        ("write_text_file", {"path": str(file), "text": "replaced"}),
        ("run_powershell", {"command": "exit"}),
        ("open_target", {"target": str(tmp_path / "setup.exe")}),
        ("press_keys", {"keys": "shift+delete"}),
        ("click_screen", {"x": 0, "y": 0, "target": "Delete all"}),
    ):
        assert registry.get(name).risk_for({"window": 0, **arguments}) == Risk.SENSITIVE
    denied = asyncio.run(
        registry.run("delete_item", {"path": str(file)}, PermissionGate())
    )
    assert not denied.ok
    assert file.read_text(encoding="utf-8") == "keep"


def test_reads_system_state(registry):
    assert call(registry, "system_info")["memory_total_gb"] > 0
    assert 0 <= call(registry, "get_volume")["percent"] <= 100
    assert call(registry, "list_apps")
    assert call(registry, "list_processes")
    assert call(registry, "list_services")
    assert Path(call(registry, "user_folders")["Desktop"]).is_absolute()