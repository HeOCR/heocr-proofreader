"""A library in iCloud: macOS keeps a book's files only in the cloud when the disk is short, and reading one waits for its
download as long as iCloud takes. Nothing on the library screen may wait for that while holding the window's actions."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

import heocr_proofreader.store as store_module
from heocr_proofreader.intake import create_book
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import UI, Api
from heocr_proofreader.workflow import Session
from support import SCANS, parts

INDEX = (UI / "index.html").read_text(encoding="utf-8")


def evicted_library(tmp_path, monkeypatch, fail=False):
    """Two books; every file of the far one is only in iCloud, and reading one waits until ``release`` is set."""
    near = create_book(SCANS, tmp_path, "קרוב")
    far = create_book(SCANS, tmp_path, "רחוק")
    release, reading = Event(), []
    real = open

    def download(path, *args, **kwargs):
        if Path(path).is_relative_to(far.folder) and (args[:1] or [kwargs.get("mode", "r")])[0] == "rb":  # a download
            reading.append(Path(path))
            assert release.wait(5)
            if fail:
                raise OSError(60, "Operation timed out")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(store_module, "_dataless", lambda path: path.is_relative_to(far.folder) and path.name != "book.json")
    monkeypatch.setattr(store_module, "open", download, raising=False)
    monkeypatch.setattr(store_module, "DOWNLOAD_WAITS", (0, 0))
    monkeypatch.setattr(Settings, "save", lambda self: None)
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1, FOLDER=2)))
    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **kw: None)
    return api, near, far, release, reading


def quick(call):
    start = time.monotonic()
    result = call()
    assert time.monotonic() - start < 1.5, "waited for iCloud on the bridge"
    return result


def test_a_book_in_icloud_is_downloaded_off_the_bridge_and_everything_else_keeps_working(tmp_path, monkeypatch):
    api, near, far, release, reading = evicted_library(tmp_path, monkeypatch)
    try:
        waiting = quick(lambda: api.open_book(far.folder.name))
        assert waiting["loading"] and waiting["cloud"] and reading  # it began the download, and did not wait for it
        files = sum(1 for path in far.folder.rglob("*") if path.is_file() and path.name != "book.json")
        assert quick(lambda: api.book_download(far.folder.name))["total"] == files
        assert len(reading) == len(set(reading))  # one download for the book, however often the window asks
        assert quick(lambda: api.preference("updates", "no"))["updates"] == "no"
        assert quick(lambda: api.new_book("files")) is None
        assert quick(lambda: api.library())  # the library can be read again
        for _ in range(20):  # on a slow computer looking at its files takes longer than one wait: the window asks again
            if not (opened := quick(lambda: api.open_book(near.folder.name))).get("loading"):
                break
        assert opened["title"] == "קרוב"  # another book opens meanwhile
    finally:
        release.set()
    for _ in range(50):
        if not api.book_download(far.folder.name)["loading"]:
            break
    assert api.book_download(far.folder.name) == {"loading": False}
    assert api.open_book(far.folder.name)["title"] == "רחוק"
    api._stop()


def test_a_download_that_fails_says_so_and_can_be_tried_again(tmp_path, monkeypatch):
    api, _near, far, release, reading = evicted_library(tmp_path, monkeypatch, fail=True)
    release.set()
    for _ in range(50):
        found = api.book_download(far.folder.name)
        if not found.get("loading"):
            break
    assert found["error"] == "cloud_unavailable"
    assert (far.folder / found["file"]).is_file()  # the file that did not come is named
    assert reading.count(far.folder / found["file"]) == 3  # after it was asked for three times
    assert api.open_book(far.folder.name)["error"] == "cloud_unavailable"
    monkeypatch.setattr(store_module, "_dataless", lambda path: False)  # back on the disk now
    assert api.open_book(far.folder.name)["title"] == "רחוק"
    api._stop()


def test_a_book_that_is_slow_to_list_opens_once_its_download_check_is_done(tmp_path, monkeypatch):
    """A large book on a slow disk takes longer than a poll to list, though none of its files is in iCloud. Once the
    window has been told that the book is ready, opening it must not list it again and give up after a poll."""
    api, near, _far, release, _reading = evicted_library(tmp_path, monkeypatch)
    release.set()
    real = Store.download
    monkeypatch.setattr(Store, "download", lambda store, progress=lambda left, total: None: (time.sleep(0.5), real(store, progress))[1])
    for _ in range(50):
        if not api.book_download(near.folder.name).get("loading"):
            break
    opened = api.open_book(near.folder.name)
    assert opened.get("title") == "קרוב", opened
    api._stop()


def test_a_book_still_in_icloud_is_removed_without_downloading_it(tmp_path, monkeypatch):
    api, near, far, _release, _reading = evicted_library(tmp_path, monkeypatch)
    monkeypatch.setattr(store_module, "_dataless", lambda path: path.is_relative_to(far.folder))
    real = Store.book
    monkeypatch.setattr(Store, "book", lambda store: pytest.fail("read a book still in iCloud") if store.folder == far.folder else real(store))
    assert quick(lambda: api.delete_books([far.folder.name])) == {"removed": 1}
    assert not far.folder.exists() and near.folder.exists()


def test_download_reads_only_the_files_that_are_in_icloud(tmp_path, monkeypatch):
    store = create_book(SCANS, tmp_path, "רחוק")
    page = store.book().pages[0]
    evicted = {store.folder / "book.json", next(store.page_folder(page).iterdir())}
    monkeypatch.setattr(store_module, "_dataless", lambda path: path in evicted)
    read, progress = [], []
    real = open
    monkeypatch.setattr(store_module, "open", lambda path, *a, **k: read.append(Path(path)) or real(path, *a, **k), raising=False)
    store.download(lambda left, total: progress.append((left, total)))
    assert set(read) == evicted and len(read) == 2
    assert progress == [(2, 2), (1, 2), (0, 2)]
    store.download()  # nothing evicted: nothing read
    monkeypatch.setattr(store_module, "_dataless", lambda path: False)
    read.clear()
    store.download()
    assert read == []


def test_a_book_s_files_are_asked_of_icloud_several_at_a_time(tmp_path, monkeypatch):
    store = create_book(SCANS, tmp_path, "רחוק")
    evicted = [path for path in store.folder.rglob("*") if path.is_file()]
    monkeypatch.setattr(store_module, "_dataless", lambda path: True)
    monkeypatch.setattr(store_module, "DOWNLOADS", 3)
    together, real, read = Barrier(3), open, []

    def download(path, *args, **kwargs):
        read.append(Path(path))
        if len(read) <= 3:
            together.wait(5)  # goes on only when three files are being read at once
        return real(path, *args, **kwargs)

    monkeypatch.setattr(store_module, "open", download, raising=False)
    progress = []
    store.download(lambda left, total: progress.append(left))
    assert sorted(read) == sorted(evicted) and progress == list(range(len(evicted), -1, -1))


def test_a_file_that_comes_the_second_time_is_no_failure(tmp_path, monkeypatch):
    store = create_book(SCANS, tmp_path, "רחוק")
    shaky, tries, real = store.folder / "book.json", [], open

    def download(path, *args, **kwargs):
        if Path(path) == shaky:
            tries.append(1)
            if len(tries) == 1:
                raise OSError(60, "Operation timed out")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(store_module, "_dataless", lambda path: True)
    monkeypatch.setattr(store_module, "DOWNLOAD_WAITS", (0, 0))
    monkeypatch.setattr(store_module, "open", download, raising=False)
    progress = []
    store.download(lambda left, total: progress.append(left))
    assert len(tries) == 2 and progress[-1] == 0


def test_an_icloud_that_never_answers_is_told_and_not_waited_for(tmp_path, monkeypatch):
    store = create_book(SCANS, tmp_path, "רחוק")
    release, real = Event(), open
    monkeypatch.setattr(store_module, "_dataless", lambda path: True)
    monkeypatch.setattr(store_module, "DOWNLOAD_STALLED", 0.2)
    monkeypatch.setattr(store_module, "open", lambda path, *a, **k: (release.wait(5), real(path, *a, **k))[1], raising=False)
    try:
        with pytest.raises(OSError) as stalled:
            quick(store.download)
        assert Path(stalled.value.filename).is_file()
    finally:
        release.set()


def test_a_file_icloud_refuses_ends_the_download_at_once(tmp_path, monkeypatch):
    """The other files may still be waiting for iCloud then: they are not waited for."""
    store = create_book(SCANS, tmp_path, "רחוק")
    release, refused, real = Event(), store.folder / "book.json", open

    def download(path, *args, **kwargs):
        if Path(path) == refused:
            raise OSError(60, "Operation timed out")
        release.wait(5)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(store_module, "_dataless", lambda path: True)
    monkeypatch.setattr(store_module, "DOWNLOAD_WAITS", (0, 0))
    monkeypatch.setattr(store_module, "open", download, raising=False)
    try:
        with pytest.raises(OSError, match="timed out") as refusal:
            quick(store.download)
        assert Path(refusal.value.filename) == refused
    finally:
        release.set()


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_every_library_button_works_while_the_library_and_a_book_are_still_downloading(capsys):
    """The window's own script, on a stand-in page: the library is in iCloud and still loading, a book is opened and its
    download never ends. Every button on the library screen must still do its work, and none may find the actions held."""
    ids = []
    # Contribute is in the shared menu. The question about updates is now in Settings.
    for part in (INDEX[INDEX.index('<button id="contribute"'):INDEX.index('<button id="book-settings"')],
                 INDEX[INDEX.index('<div id="updates-ask"'):INDEX.index('<label id="updates-toggle"')],
                 INDEX[INDEX.index('<div id="welcome-actions"'):INDEX.index('<main id="welcome"')],
                 INDEX[INDEX.index('<main id="welcome"'):INDEX.index('<main id="book"')]):
        ids += [tag.split('id="')[1].split('"')[0] for tag in part.split("<button")[1:] if 'id="' in tag.split(">")[0]]
    assert {"welcome-open", "open-folder", "updates-yes", "updates-no", "library-retry", "remove-all-books", "library-back",
            "settings", "language", "contribute", "update-open", "update-dismiss"} <= set(ids)
    strings = (UI / "strings.json").read_text(encoding="utf-8")
    script = "\n".join((UI / name).read_text(encoding="utf-8")  # as page_html puts them together
                       for name in ("reader-notice.js", "band.js", "pictures.js", "differences.js", "proofreader.js", "credits.js"))
    harness = HARNESS.replace("IDS", json.dumps(ids)).replace("STRINGS_JSON", strings).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8",
                            capture_output=True, timeout=30)
    with capsys.disabled():  # in the CI log also when it passes: how long each button took to answer
        print("\n" + result.stdout.strip())
    assert result.returncode == 0, result.stdout + result.stderr


# A stand-in page: each element is a store of what the script set on it, so its handlers can be clicked.
HARNESS = r"""
const assert = require("node:assert/strict");
const made = new Map();
function element(name) {
  if (made.has(name)) return made.get(name);
  const props = {children: [], hidden: false, dataset: {}, style: {setProperty() {}, removeProperty() {}, getPropertyValue: () => ""}, value: "", checked: false, textContent: ""};
  const node = new Proxy(function () {}, {
    get(_t, key) {
      if (key in props) return props[key];
      if (key === Symbol.toPrimitive || key === "then" || typeof key === "symbol") return undefined;
      if (key === "classList") return props.classList ??= {add() {}, remove() {}, toggle() {}, contains: () => false};
      if (key === "append" || key === "replaceChildren" || key === "prepend")
        return (...nodes) => { if (key !== "append" && key !== "prepend") props.children = []; props.children.push(...nodes); };
      if (key === "querySelectorAll") return () => [];
      if (key === "querySelector" || key === "closest") return selector => element(`${name} ${selector}`);
      if (key === "showModal") return () => { props.open = true; };
      if (key === "close") return () => { props.open = false; };
      if (key === "getBoundingClientRect") return () => ({top: 0, left: 0, width: 0, height: 0, bottom: 0, right: 0});
      if (key === "open") return false;
      return props[key] = typeof key === "string" && /^[a-z]+[A-Z]|^(focus|blur|scroll|remove|setAttribute|removeAttribute|getAttribute|select|click|dispatchEvent|animate|contains)$/.test(key)
        ? () => undefined : undefined;
    },
    set(_t, key, value) { props[key] = value; return true; },
  });
  made.set(name, node);
  return node;
}
let created = 0;
const document = element("document");
Object.assign(document, {
  getElementById: id => element("#" + id),
  createElement: tag => element(`<${tag}>${created++}`), createElementNS: (_ns, tag) => element(`<${tag}>${created++}`),
  createTextNode: text => ({textContent: text}),
  querySelector: selector => selector.includes("[open]") ? null : element(selector),
  querySelectorAll: () => [],
  addEventListener() {}, removeEventListener() {},
  documentElement: element("html"), body: element("body"), activeElement: element("body"), fonts: Object.assign(element("fonts"), {ready: Promise.resolve(), addEventListener() {}}),
});
const STRINGS = STRINGS_JSON;
const DOWNLOAD_MS = 2500, LIMIT_MS = 300;
const calls = [];
const library = [{id: "b1", title: "ספר בדוי", total: 8, done: null, page: 1, started: false, opened: ""}];
let downloaded = false;
const answers = {
  preferences: () => ({language: "he", consent: "no", updates: "unasked", text_face: "serif", text_size: 0, scan_share: 0.5}),
  library: () => ({loading: true, cloud: true, books: library}),  // the library is in iCloud and still loading
  book_download: () => downloaded ? {loading: false} : {loading: true, cloud: true, left: 5, total: 8},
  // Before its files are here, opening would wait as long as iCloud takes.
  open_book: () => downloaded ? ({id: "b1", title: "ספר בדוי", pages: [{id: "p1", state: "new"}], position: {page: "p1", token: null}}) : new Promise(() => {}),
  preference: (name, value) => ({[name]: value}),
  delete_books: () => ({removed: 1}),
  updates: () => [], donation_status: () => ({}), donation_pages: () => ({pages: []}), credits: () => [],
  new_version: () => null, library_folder: () => null,
};
const window = {
  previewOpen: false, addEventListener() {}, matchMedia: () => ({matches: false, addEventListener() {}}),
  getSelection: () => ({removeAllRanges() {}}), devicePixelRatio: 1, innerWidth: 1000, innerHeight: 800,
  pywebview: {api: new Proxy({}, {get: (_t, name) => async (...args) => {
    calls.push(name);
    return name in answers ? answers[name](...args) : null;
  }})},
};
const navigator = {platform: "MacIntel", userAgent: "node", clipboard: {}};
const localStorage = {getItem: () => null, setItem() {}};
const location = {href: ""};
const ResizeObserver = class { observe() {} disconnect() {} }, IntersectionObserver = ResizeObserver, MutationObserver = ResizeObserver;
const requestAnimationFrame = callback => setTimeout(callback, 0), cancelAnimationFrame = () => {};
const getComputedStyle = () => ({getPropertyValue: () => ""});
const setInterval = () => 0;
const tick = (ms = 0) => new Promise(resolve => setTimeout(resolve, ms));
const body = SCRIPT.replace(/\bsetTimeout\(poll, 400\)/, "0");  // the event poll is not part of this
const run = new Function("document", "window", "navigator", "localStorage", "location", "ResizeObserver",
  "IntersectionObserver", "MutationObserver", "requestAnimationFrame", "cancelAnimationFrame", "getComputedStyle",
  "setInterval", "STRINGS", "APP_VERSION", "test", body + "\n;return test({state});");
run(document, window, navigator, localStorage, location, ResizeObserver, IntersectionObserver, MutationObserver,
    requestAnimationFrame, cancelAnimationFrame, getComputedStyle, setInterval, STRINGS, "0.0.0",
    async ({state}) => {
  await tick(50);  // ready(): preferences, then the library starts loading from iCloud
  assert.equal(state.busy, false);
  const row = element("#books").children[0];
  assert.ok(row, "the book that has loaded is listed");
  const clickable = node => node?.onclick ? node : (node?.children ?? []).map(clickable).find(Boolean);
  const openRow = clickable(row);
  // Open the listed book: its files are in iCloud and their download does not end.
  const opening = openRow.onclick();
  const clickedOpen = performance.now();
  setTimeout(() => { downloaded = true; }, DOWNLOAD_MS);  // the book's files arrive from iCloud after a while
  await tick(50);
  assert.ok(calls.includes("book_download") || calls.includes("open_book"), "the book was asked for");
  state.cameFrom = {id: "b1"};
  // The first response after "Open": the update question's "Not now", clicked right away.
  const notNow = element("#updates-no").onclick;
  const asked = calls.length;
  notNow();
  while ((calls.length === asked || state.busy) && performance.now() - clickedOpen < DOWNLOAD_MS + 1000) await tick(5);
  const firstResponse = performance.now() - clickedOpen;
  console.log(`first response after Open: ${Math.round(firstResponse)} ms`);
  assert.ok(firstResponse < LIMIT_MS, `the first click after Open waited ${Math.round(firstResponse)} ms`);
  // Its row's button says it is downloading (and, on hover, why it does not open yet).
  const action = () => element("#books").children[0].children[1];
  const downloading = () => [STRINGS.he.bookDownloading, STRINGS.en.bookDownloading].includes(action().textContent);
  assert.ok(downloading());
  for (const id of IDS) {
    const handler = element("#" + id).onclick;
    if (!handler) continue;
    assert.equal(state.busy, false, `the actions were held when ${id} was clicked`);
    const before = calls.length, start = performance.now();
    handler({preventDefault() {}, stopPropagation() {}, target: element("#" + id)});
    if (["welcome-open", "open-folder", "updates-yes", "updates-no", "library-retry", "settings", "update-open"].includes(id)) {
      while (calls.length === before && performance.now() - start < LIMIT_MS) await tick(5);
      assert.ok(calls.length > before, `${id} did nothing within ${LIMIT_MS} ms`);
      console.log(`${id} answered in ${Math.round(performance.now() - start)} ms`);
    }
    // Its own short action ends. While a file is being chosen, a click on another "open" button is rightly ignored.
    while ((state.busy || state.importing) && performance.now() - start < LIMIT_MS) await tick(5);
    assert.ok(!state.busy && !state.importing, `${id} left the actions held`);
  }
  assert.equal(calls.filter(name => name === "new_book").length, 2);  // "open file" and "open folder", each by its own click
  assert.ok(calls.filter(name => name === "preference").length >= 2);
  // And a remove, with its confirmation.
  element("#remove-all-books").onclick();
  element("#remove-confirm").onclick();
  await tick(20);
  assert.ok(calls.includes("delete_books"));
  await opening;  // opening a file ended the wait for the book, without opening it
  assert.ok(!calls.includes("open_book") || downloaded);
  // Open it again; its row shows the wait, and once its download ends, it opens.
  downloaded = false;
  const again = clickable(element("#books").children[0]).onclick();
  await tick(50);
  assert.equal(state.busy, false);
  assert.ok(downloading(), "the book's row says it is downloading");
  state.busy = true;  // another button is at work in the moment the download ends: the open waits for it, and is not dropped
  downloaded = true;
  await tick(600);
  assert.ok(!calls.includes("open_book"));
  state.busy = false;
  await again;
  assert.ok(calls.includes("open_book"));
  assert.ok(!downloading(), "the row's wait ends with it");
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""
