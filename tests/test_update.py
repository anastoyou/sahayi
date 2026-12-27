"""Offering a new version on the main PC and installing it on another one."""

import asyncio
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from sahayi import __version__, share, update
from sahayi.core.errors import AgentError
from sahayi.update import Release, Updater
from sahayi.window import AppWindow, win32con, win32gui


@pytest.fixture
def database(monkeypatch, tmp_path):
    """Stands in for the Neon database, with one row for updates."""
    rows = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query, params = asked["query"], asked["params"]
            found = []
            if query.startswith("INSERT INTO sahayi_update"):
                rows[params[0]] = dict(zip(("version", "sha256", "package"), params[1:]))
            elif query.startswith("SELECT version"):
                row = rows.get(params[0])
                found = [{k: row[k] for k in ("version", "sha256")}] if row else []
            elif query.startswith("SELECT package"):
                found = [{"package": rows[params[0]]["package"]}]
            missing = query.startswith("SELECT") and not rows
            answer = {"code": "42P01"} if missing else {"rows": found}
            self.send_response(400 if missing else 200)
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    link = tmp_path / "gateway-link.json"
    link.write_text(json.dumps({"database": "unused", "instance": "main"}))
    monkeypatch.setattr(update, "LINK_FILE", link)
    monkeypatch.setenv("SAHAYI_DATA_DIR", str(tmp_path / "data"))
    for module in (share, update):
        monkeypatch.setattr(
            module, "sql_request",
            lambda _, query, params: {
                "url": f"http://127.0.0.1:{server.server_port}",
                "json": {"query": query, "params": params},
            },
        )
    yield rows
    server.shutdown()
    server.server_close()


@pytest.fixture
def offered(database, monkeypatch):
    """What the main PC would offer now, under a higher version number."""
    monkeypatch.setattr(
        share, "_run",
        lambda _, query, params=(): share.httpx.post(
            **share.sql_request("", query, list(params))
        ).json().get("rows", []),
    )
    monkeypatch.setattr(share, "__version__", "9.0.0")
    share._offer_update("owner", "main", share._files())
    return database


def test_nothing_was_offered_yet(database):
    assert update.latest() is None


def test_another_pc_installs_what_the_main_pc_offers(offered, tmp_path, monkeypatch):
    helped = []
    monkeypatch.setattr(update, "_start_helper", helped.append)
    root = tmp_path / "Sahayi"
    (root / "sahayi").mkdir(parents=True)
    (root / "sahayi" / "old.py").write_text("gone in the new version")
    (root / "requirements.txt").write_bytes((update.ROOT / "requirements.txt").read_bytes())
    (root / "gateway-link.json").write_text("of this PC")
    (root / "notes.txt").write_text("from the user")
    release = update.latest()
    assert release.version == "9.0.0" and update.is_newer(release.version)
    update.install(release, root)
    assert (root / "sahayi" / "update.py").exists() and (root / "start.bat").exists()
    assert not (root / "sahayi" / "old.py").exists()
    assert (root / "gateway-link.json").read_text() == "of this PC"
    assert (root / "notes.txt").exists() and not (root / update.ASIDE).exists()
    assert helped == [root]


def test_refuses_a_package_that_was_changed(offered, tmp_path):
    offered["main"]["package"] = "bm90IHRoZSBwYWNrYWdl"
    with pytest.raises(AgentError, match="damaged"):
        update.install(update.latest(), tmp_path)


def test_keeps_the_old_version_when_the_new_one_does_not_load(tmp_path):
    for name in ("new", "old"):
        (tmp_path / name / "sahayi").mkdir(parents=True)
        (tmp_path / name / "requirements.txt").write_text("")
    (tmp_path / "new" / "sahayi" / "__main__.py").write_text("this is not Python")
    with pytest.raises(AgentError, match="does not start"):
        update._try_out(tmp_path / "new", tmp_path / "old")


def test_a_failed_update_is_undone(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    for folder in (old, new):
        (folder / "sahayi").mkdir(parents=True)
        (folder / "sahayi" / "text").write_text(folder.name)

    def broken(source, target):
        update.Path(target).mkdir()
        raise OSError("The disk is full")

    monkeypatch.setattr(update.shutil, "copytree", broken)
    with pytest.raises(OSError, match="full"):
        update.take_place(new, old)
    assert (old / "sahayi" / "text").read_text() == "old"
    assert [path.name for path in old.iterdir()] == ["sahayi"]


def test_a_git_folder_pulls_but_never_over_own_changes(tmp_path):
    def git(*arguments, folder):
        name = ("-c", "user.name=Test", "-c", "user.email=test@example.com")
        command = ["git", *name, *arguments]
        subprocess.run(command, cwd=folder, check=True, capture_output=True)

    main, other = tmp_path / "main", tmp_path / "other"
    (main / "sahayi").mkdir(parents=True)
    file = main / "sahayi" / "__init__.py"
    file.write_text('__version__ = "1.0.0"\n')
    git("init", folder=main)
    git("add", ".", folder=main)
    git("commit", "-m", "one", folder=main)
    git("clone", str(main), str(other), folder=tmp_path)
    with pytest.raises(AgentError, match="not in the Git repository"):
        update._pull(Release("2.0.0", ""), other)
    file.write_text('__version__ = "2.0.0"\n')
    git("commit", "-am", "two", folder=main)
    copy = other / "sahayi" / "__init__.py"
    copy.write_text("own change")
    with pytest.raises(AgentError, match="were changed"):
        update._pull(Release("2.0.0", ""), other)
    git("checkout", ".", folder=other)
    update._pull(Release("2.0.0", ""), other)
    assert "2.0.0" in copy.read_text()


def test_the_app_leaves_only_after_a_successful_update(offered, monkeypatch):
    events, done = [], []

    async def tell(event):
        events.append(event)

    async def work(problem):
        def install(release):
            if problem:
                raise AgentError(problem)
            done.append(release.version)

        monkeypatch.setattr(update, "install", install)
        busy = iter([True, False])
        updater = Updater(tell, lambda: next(busy))
        with pytest.raises(AgentError, match="no new version"):
            updater.require_update()
        await updater.check()
        await updater.install(lambda: done.append("left"))
        return updater.state()

    state = asyncio.run(work("It did not work."))
    assert state["problem"] == "It did not work." and not state["installing"] and not done
    assert asyncio.run(work(""))["installing"]
    assert done == ["9.0.0", "left"]


def test_versions():
    assert update.is_newer("0.10.0", "0.9.1") and not update.is_newer(__version__)


def test_pin_asks_until_the_window_is_really_above(monkeypatch):
    view = AppWindow()
    requests = []
    monkeypatch.setattr(AppWindow, "_handle", 0)
    monkeypatch.setattr(
        win32gui, "SetWindowPos", lambda _, place, *rest: requests.append(place)
    )
    answers = iter([False, True])
    monkeypatch.setattr(view, "_is_above_others", lambda: next(answers))
    view._keep_on_top(True)
    above, among = win32con.HWND_TOPMOST, win32con.HWND_NOTOPMOST
    assert requests == [above, among, above]


def test_python_can_wait_and_start_again(monkeypatch):
    started = []
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
    monkeypatch.setattr(update.subprocess, "Popen", lambda *a, **_: started.append(a[0]))
    update.start_again(process.pid)
    assert process.poll() is not None
    assert started and started[0][-1].endswith(("sahayi", "start.bat"))
