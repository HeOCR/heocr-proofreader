"""Drive the packaged Proofreader code in hidden native WebKit or WebView2.

Run with the app directory containing heocr_proofreader and its app_packages
directory. Keep the case manifest, PDFs, preferences and exports in scratch.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import threading
import time
import traceback
import unicodedata
import zipfile
from importlib.metadata import version
from pathlib import Path
from xml.etree import ElementTree

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--app", type=Path, required=True)
parser.add_argument("--packages", type=Path, required=True)
inputs = parser.add_mutually_exclusive_group(required=True)
inputs.add_argument("--cases", type=Path)
inputs.add_argument("--invented-scans", type=Path)
parser.add_argument("--sample-index", type=int, help="Walk one case in a separate native process")
parser.add_argument("--work", type=Path, required=True)
args = parser.parse_args()
args.work = args.work.resolve()
args.work.mkdir(parents=True, exist_ok=False)

os.environ["HEOCR_PROOFREADER_HOME"] = str(args.work / "preferences")
os.environ["HEOCR_PROOFREADER_WINDOW_CHECK"] = str(args.work / "walk.json")
os.environ["HEOCR_PROOFREADER_INSTALL_TEST"] = str(args.work)
sys.path[:0] = [str(args.app.resolve()), str(args.packages.resolve())]

import webview
from heocr_proofreader import app, services
from heocr_proofreader.services.keys import Memory
from heocr_proofreader.window import check

if args.invented_scans:
    from heocr_proofreader.window.check_install import make_pdf

    fixture = args.work / "ספר בדיקה מומצא.pdf"
    make_pdf(args.invented_scans, fixture)
    cases = [{"file": str(fixture), "he": {"title": "ספר בדיקה מומצא"}}]
else:
    cases = json.loads(args.cases.read_text("utf-8"))
    for case in cases:
        case["file"] = str((args.cases.parent / case["file"]).resolve())
        if not Path(case["file"]).is_file():
            raise FileNotFoundError(case["file"])
if args.sample_index is not None:
    if not 1 <= args.sample_index <= len(cases):
        parser.error("sample index is outside the manifest")
    cases = [cases[args.sample_index - 1]]

services._keys = Memory()
width, height, scale = (1093, 614, 1.25) if sys.platform == "win32" else (1280, 800, 2)
create = webview.create_window
native_api = None


def create_hidden(*pos, **kw):
    global native_api
    assert kw["hidden"], "This walk runs in a hidden window"
    native_api = kw["js_api"]
    kw.update(width=1366 if sys.platform == "win32" else 1280, height=800)
    return create(*pos, **kw)


webview.create_window = create_hidden


def watch(window, report_path):
    files = {}

    def pick(kind, **_opts):
        if kind == webview.FileDialog.OPEN:
            return [files["input"]]
        if kind == webview.FileDialog.SAVE:
            return [files["output"]]
        raise AssertionError(f"Unexpected file dialog {kind}")

    window.create_file_dialog = pick

    def js(expression):
        return window.evaluate_js(expression)

    def read(expression):
        return json.loads(js(f"JSON.stringify({expression})"))

    def wait(expression, timeout=40):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if js(expression):
                return
            time.sleep(.15)
        raise TimeoutError(expression)

    def click(selector):
        wait("!state.busy")
        assert js(f"(() => {{const el = document.querySelector({json.dumps(selector)}); "
                  "if (!el || el.disabled || !el.getClientRects().length) return false; "
                  "el.click(); return true;})()"), selector

    def fill(element, value):
        js(f"$({json.dumps(element)}).value = {json.dumps(value)}; "
           f"$({json.dumps(element)}).dispatchEvent(new Event('input', {{bubbles: true}}));")

    def book_action(selector):
        if not js("$('book-menu').open"):
            click("#book-menu summary")
        click(selector)

    def devtools(method, settings):
        from System import Func, Object
        from webview.platforms.winforms import BrowserView

        control = BrowserView.instances[window.uid].webview
        payload = json.dumps(settings)
        task = control.Invoke(Func[Object](lambda: control.CoreWebView2.CallDevToolsProtocolMethodAsync(method, payload)))
        assert task.Wait(10000), f"WebView2 did not complete {method}"

    def fit():
        if sys.platform == "win32":
            devtools("Emulation.setDeviceMetricsOverride", {
                "width": width, "height": height, "deviceScaleFactor": scale,
                "screenWidth": width, "screenHeight": height, "mobile": False,
            })
        else:
            for _ in range(3):
                current_width, current_height = read("[innerWidth, innerHeight]")
                if (current_width, current_height) == (width, height):
                    break
                window.resize(window.width + width - current_width, window.height + height - current_height)
                time.sleep(.4)
        viewport = read("[innerWidth, innerHeight, devicePixelRatio]")
        if sys.platform == "win32" and viewport != [width, height, scale]:
            raise AssertionError(f"Unexpected WebView2 viewport: {viewport!r}")
        return viewport

    def finish_choice():
        selector = '#finish-dialog button[value="finish"]'
        if sys.platform != "win32":
            click(selector)
            return
        wait("!state.busy")
        x, y = read(f"(() => {{const el = document.querySelector({json.dumps(selector)}); "
                    "el.scrollIntoView({block: 'nearest'}); const r = el.getBoundingClientRect(); "
                    "return [r.x + r.width / 2, r.y + r.height / 2];})()")
        for kind, buttons in (("mousePressed", 1), ("mouseReleased", 0)):
            devtools("Input.dispatchMouseEvent", {"type": kind, "button": "left", "buttons": buttons,
                                                   "x": x, "y": y, "clickCount": 1})

    def page_reading():
        return {
            "readers": read("state.view.readings.map(({reader,status,reason,seconds}) => ({reader,status,reason,seconds}))"),
            "busy_readers": read("state.view.busy"),
            "lines": read("(state.view.text?.lines ?? []).reduce((a,line) => (a[line.kind]=(a[line.kind]||0)+1,a),{})"),
            "places": read("state.view.review?.places?.length ?? 0"),
            "required": read("state.view.review?.required ?? 0"),
        }

    def ready_page():
        try:
            wait("!state.busy && state.view && $('image').naturalWidth > 0 && "
                 "['heocr','heocr-n2'].every(id => state.view.readings.some(r => r.reader === id))", 135)
        except TimeoutError:
            if not js("state.view?.text?.lines?.length && $('image').naturalWidth > 0"):
                raise
        return page_reading()

    def visible(selector):
        return js(f"(() => {{const r = document.querySelector({json.dumps(selector)})?.getBoundingClientRect(); "
                  "return Boolean(r && r.top >= 0 && r.bottom <= innerHeight && r.width > 0 && r.height > 0);})()")

    def walk():
        result = {"host": sys.platform, "system": platform.platform(),
                  "target": [width, height, scale], "cases": []}
        marker = "מִלַּתבְּדִיקָה"
        try:
            assert window.events.loaded.wait(90), "Native window did not load"
            wait("$('consent-dialog').open")
            result["viewport"] = fit()
            result["engine"] = js("navigator.userAgent")
            result["version"] = js("APP_VERSION")
            result["ocr_version"] = version("heocr")
            result["language"] = js("document.documentElement.lang")
            assert result["language"] == "he", "The first launch did not open in Hebrew"
            js("""(() => {
                window.familyTrace = [];
                const track = (name, stage) => {
                    familyTrace.push([name, stage, Math.round(performance.now())]);
                    if (familyTrace.length > 50) familyTrace.shift();
                };
                for (const name of ['new_book', 'call', 'scan', 'remember']) {
                    const original = window.pywebview.api[name];
                    window.pywebview.api[name] = async (...args) => {
                        const operation = name === 'call' ? args[0] : name;
                        track(operation, 'start');
                        try { return await original.apply(window.pywebview.api, args); }
                        finally { track(operation, 'return'); }
                    };
                }
                const decode = HTMLImageElement.prototype.decode;
                HTMLImageElement.prototype.decode = async function() {
                    track('image at ' + this.src.length + ' characters', 'decode start');
                    try { return await decode.call(this); }
                    finally { track('image', 'decode return'); }
                };
            })()""")
            click("#consent-no")
            wait("state.consent === 'no' && !$('consent-dialog').open")
            for index, case in enumerate(cases, 1):
                files["input"] = case["file"]
                target = args.work / f"{index:02}.docx"
                files["output"] = str(target)
                record = {"sample": Path(files["input"]).name, "friction": []}
                result["cases"].append(record)
                try:
                    record["step"] = "open"
                    started = time.monotonic()
                    click("#welcome-open")
                    wait("$('book-dialog').open", 75)
                    record["pages"] = js("state.book.pages.length")
                    fill("book-title-input", case["he"]["title"])
                    click('input[name="public_domain"][value="yes"]')
                    if case.get("source"):
                        fill("scan-from", case["source"])
                    if args.invented_scans:
                        click('input[name="print"][value="old"]')
                    record["print"] = js("document.querySelector('input[name=print]:checked').value")
                    click("#save-book")
                    wait("!state.busy && !$('book-dialog').open")
                    record["step"] = "read"
                    if js("!$('reading-page').hidden") and not visible("#text-status"):
                        record["friction"].append("The first-page reading message is outside the window")
                    wait("!state.busy && state.view && $('image').naturalWidth > 0 && "
                         "(state.view.text?.lines?.length || state.view.blank || "
                         "['heocr','heocr-n2'].every(id => state.view.readings.some(r => r.reader === id)))", 135)
                    record["draft_seconds"] = round(time.monotonic() - started, 2)
                    record.update(ready_page())
                    record["both_readers_seconds"] = round(time.monotonic() - started, 2)
                    if record["draft_seconds"] > 25:
                        record["friction"].append("Initial wait exceeded 25 seconds")
                    if record["busy_readers"]:
                        record["friction"].append("A reader was still busy after the first-page wait")
                    if not js("state.view.blank") and any(reader["status"] != "ok" for reader in record["readers"]):
                        record["friction"].append("An OCR reader returned no successful reading")
                    if js("state.view.blank"):
                        record["step"] = "confirm blank opening scan"
                        before = js("state.page")
                        click("#confirm-blank")
                        wait(f"!state.busy && state.page !== {json.dumps(before)}")
                        record["blank_opening"] = True
                        record["first_text_page"] = ready_page()
                    record["step"] = "correct"
                    body = "#lines :is(.line-text, .line-verse) .word:not(.unread)"
                    marked = f"{body}:is(.strong, .soft)"
                    fallback = "#lines :is(.line-heading, .line-caption, .line-footnote) .word:not(.unread)"
                    for selector in (marked, body, fallback):
                        if js(f"Boolean(document.querySelector({json.dumps(selector)}))"):
                            click(selector)
                            break
                    else:
                        raise AssertionError("The first text page has no selectable word that can appear in Word")
                    wait("state.editor?.mode === 'word'")
                    if not visible("#editor-input") or not visible("#editor-save"):
                        record["friction"].append("The correction or Save button opens below the visible window")
                    record["reading_choices"] = js("$('choices').childElementCount")
                    if js("""[...$('choices').children].some(card => {
                        const shortcut = card.querySelector('kbd').getBoundingClientRect();
                        const name = card.querySelector('.reader-names').getBoundingClientRect();
                        return name.width > 0 && shortcut.left < name.right && shortcut.right > name.left &&
                            shortcut.top < name.bottom && shortcut.bottom > name.top;
                    })"""):
                        record["friction"].append("A reading shortcut overlaps the reader's name")
                    fill("editor-input", marker)
                    click("#editor-save")
                    wait(f"!state.busy && tokens().some(w => w.text === {json.dumps(marker)})")
                    record["step"] = "finish page"
                    before = js("state.page")
                    record["ink_decisions"] = js("state.view.review.required")
                    for remaining in range(record["ink_decisions"], 0, -1):
                        click("#done")
                        wait("!state.busy && state.view.review.places.some(place => place.required && "
                             "place.token === state.selected) && !$(\"editor\").hidden")
                        if not visible("#editor-input") or not visible("#editor-save"):
                            record["friction"].append("An unread place opened with the editor or Save below the window")
                        # Exercise typing on unread ink. The literal QA text remains in the temporary book.
                        fill("editor-input", "שׁוּרַתבְּדִיקָה")
                        click("#editor-save")
                        wait(f"!state.busy && state.view.review.required < {remaining}")
                    click("#done")
                    wait(f"$('finish-dialog').open || state.page !== {json.dumps(before)}")
                    if js("$('finish-dialog').open"):
                        finish_choice()
                    wait(f"!state.busy && state.page !== {json.dumps(before)}")
                    record["first_page_done"] = True
                    record["step"] = "read next page"
                    second_started = time.monotonic()
                    record["second_page"] = ready_page()
                    record["second_wait_seconds"] = round(time.monotonic() - second_started, 2)
                    if record["second_page"]["busy_readers"]:
                        record["friction"].append("A reader was still busy after the second-page wait")
                    if any(reader["status"] != "ok" for reader in record["second_page"]["readers"]):
                        record["friction"].append("An OCR reader returned no successful reading on the second page")
                    if record["second_page"]["places"] >= 100:
                        record["friction"].append("The second page has at least 100 places to review")
                    record["step"] = "export Word"
                    book_action("#export")
                    wait("$('export-dialog').open")
                    click("#save-export")
                    wait("!$('export-path').hidden && $('export-path').textContent.endsWith('.docx')", 90)
                    with zipfile.ZipFile(target) as docx:
                        contents = " ".join("".join(ElementTree.fromstring(docx.read(part)).itertext())
                                            for part in ("word/document.xml", "word/footnotes.xml")
                                            if part in docx.namelist())
                        contents = unicodedata.normalize("NFC", contents)
                        assert unicodedata.normalize("NFC", marker) in contents, "Saved correction is absent from Word"
                        record["word"] = True
                    click("#close-export")
                    record["step"] = "reopen"
                    resume = js("state.page")
                    book_action("#library")
                    wait("!state.book && !state.busy")
                    title = json.dumps(case["he"]["title"])
                    assert js(f"(() => {{const item = [...document.querySelectorAll('.library-title')]"
                              f".find(el => el.textContent === {title}); if (!item) return false;"
                              "item.click(); return true;})()")
                    wait(f"state.book?.title === {title} && state.page === {json.dumps(resume)} && !state.busy")
                    record["reopened"] = True
                    record.pop("step")
                except Exception as exc:
                    record["problem"] = str(exc)
                    record["window"] = read("({busy: state.busy, opening: state.importing, "
                                            "image: [$('image').complete, $('image').naturalWidth, $('image').src.length], "
                                            "finish: [$('finish-dialog').open, $('finish-dialog').returnValue], "
                                            "status: $('status').textContent, scan: $('scan-status').textContent, "
                                            "trace: familyTrace.slice(-18)})")
                    if js("Boolean(state.view)"):
                        record["last_page"] = page_reading()
                finally:
                    # Always close only the test book. The user's desktop and files are outside this profile.
                    if js("Boolean(state.book)"):
                        js("document.querySelector('dialog[open]')?.close()")
                        wait("!state.busy")
                        book_action("#library")
                        wait("!state.book && !state.busy")
        except Exception:
            result["problem"] = traceback.format_exc()
        finally:
            if native_api is not None:
                try:
                    native_api._stop()
                except Exception:
                    result["problem"] = traceback.format_exc()
            result["ok"] = "problem" not in result and all("problem" not in case for case in result["cases"])
            report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
            os._exit(0 if result["ok"] else 1)

    threading.Thread(target=walk, daemon=True).start()


check.watch = watch
app.main()
