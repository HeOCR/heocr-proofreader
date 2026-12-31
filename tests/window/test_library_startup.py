"""A slow cloud read must not disable unrelated startup actions."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from heocr_proofreader.intake import create_book
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api, UI
from heocr_proofreader.workflow import Session
from support import SCANS, parts


def test_cloud_read_does_not_hold_the_bridge_or_start_more_downloads(tmp_path, monkeypatch):
    cloud = create_book(SCANS, tmp_path, "רחוק")
    local = create_book(SCANS, tmp_path, "קרוב")
    entered, release = Event(), Event()
    calls, dialogs = [], []
    read, stat = Store._read, Path.stat

    def metadata(path, **kwargs):
        info = stat(path, **kwargs)
        if path == cloud.folder / "book.json":
            return SimpleNamespace(st_flags=0x40000000, st_mode=info.st_mode, st_mtime=info.st_mtime)
        return info

    def slow(store, path):
        assert path.name == "book.json"
        calls.append(path.parent.name)
        if path.parent == cloud.folder:
            entered.set()
            assert release.wait(5)
        return read(store, path)

    monkeypatch.setattr(Path, "stat", metadata)
    monkeypatch.setattr(Store, "_read", slow)
    monkeypatch.setattr(Settings, "save", lambda self: None)
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1, FOLDER=2)))
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **kw: dialogs.append(mode))
    try:
        assert api.library()["loading"]
        assert entered.wait(2)
        pending = api.library(False)
        assert pending["cloud"] and [row["id"] for row in pending["books"]] == [local.folder.name]
        assert api.preference("language", "en")["language"] == "en"
        assert api.preference("updates", "no")["updates"] == "no"
        assert api.preference("consent", "yes")["consent"] == "yes"
        assert api.new_book("folder") is api.new_book("files") is None
        assert dialogs == [2, 1]
        assert api.library(False)["loading"]
        assert calls == [local.folder.name, cloud.folder.name]
    finally:
        release.set()
        assert api._library_done.wait(2)
    assert len(api.library(False)) == 2


def test_progress_survives_reopen_undo_and_legacy_upgrade_without_list_page_io(tmp_path, monkeypatch):
    store = create_book(SCANS, tmp_path)
    first, second, _ = store.book().pages
    store.change_page(first, state="done")
    store.change_page(second, state="done")
    store.change_page(second, state="open")
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    path = store.folder / "book.json"
    raw = json.loads(path.read_bytes())
    assert (raw["progress"]["total"], raw["progress"]["done"]) == (3, 1)
    with monkeypatch.context() as m:
        m.setattr(Store, "page", lambda *_: pytest.fail("library touched a page"))
        entry, = api.library()
        assert (entry["total"], entry["done"], entry["page"]) == (3, 1, 2)
        del raw["progress"]
        path.write_text(json.dumps(raw), encoding="utf-8")
        entry, = api.library()
        assert entry["total"] == 3 and entry["done"] is None
        assert "progress" not in json.loads(path.read_bytes())
    session = Session(Store(store.folder), api._settings, parts=parts(services=False))
    try:
        session.book_view()
    finally:
        session.close()
    entry, = api.library()
    assert (entry["done"], entry["page"]) == (1, 2)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the startup action guard")
def test_ready_releases_actions_before_slow_library_resolves():
    source = (UI / "proofreader.js").read_text(encoding="utf-8")
    guard = source[source.index("async function act("):source.index("function lines()")]
    loader = source[source.index("let libraryRequest"):source.index("function drawLibrary")]
    ready = source[source.index("async function ready()"):source.index("if (window.pywebview?.api?.preferences)")]
    script = r"""
const assert = require("node:assert/strict");
const state = {libraryBooks: [], epoch: 0}, window = {}, document = {};
const elements = {}, $ = id => elements[id] ??= {};
const t = key => key, calls = [];
const noop = () => {}, status = noop, translate = noop, setFace = noop, setSize = noop, setShare = noop;
const poll = noop, setTimeout = noop, setInterval = noop, refreshContribute = noop, showConsent = () => calls.push("consent");
let finish, rendered;
const drawLibrary = books => { rendered = books; };
const request = async name => {
  if (name === "preferences") return {consent: "unasked", updates: "unasked", offer_after_save: true};
  if (name === "library") return new Promise(resolve => { finish = resolve; });
  calls.push(name);
};
(async () => {
  const startup = ready();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(typeof finish, "function");
  assert.equal(state.busy, false);
  assert.equal($("library-status").textContent, "libraryLoading");
  for (const action of ["language", "updates", "folder", "files"]) await act(() => request(action));
  assert.deepEqual(calls, ["language", "updates", "folder", "files"]);
  assert.equal(state.consent, "unasked");
  assert.equal(state.offerAfterSave, true);
  assert.equal($("updates-toggle").hidden, true);
  libraryRequest++;
  finish([{title: "late"}]);
  await startup;
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(rendered, undefined);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
    subprocess.run([shutil.which("node"), "-"], input=guard + loader + ready + script,
                   text=True, encoding="utf-8", check=True, timeout=10)
