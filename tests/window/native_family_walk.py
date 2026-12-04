"""Drive the packaged Proofreader code in hidden native WebKit or WebView2.

Run with the app directory containing heocr_proofreader and its app_packages
directory. Keep the case manifest, PDFs, preferences and exports in scratch.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--app", type=Path, required=True)
parser.add_argument("--packages", type=Path, required=True)
inputs = parser.add_mutually_exclusive_group(required=True)
inputs.add_argument("--cases", type=Path)
inputs.add_argument("--invented-scans", type=Path)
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

    def fit():
        if sys.platform == "win32":
            from System import Func, Object
            from webview.platforms.winforms import BrowserView

            control = BrowserView.instances[window.uid].webview
            settings = json.dumps({"width": width, "height": height, "deviceScaleFactor": scale,
                                   "screenWidth": width, "screenHeight": height, "mobile": False})
            task = control.Invoke(Func[Object](lambda: control.CoreWebView2.CallDevToolsProtocolMethodAsync(
                "Emulation.setDeviceMetricsOverride", settings)))
            assert task.Wait(10000), "WebView2 did not apply the target viewport"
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

    def visible(selector):
        return js(f"(() => {{const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect(); "
                  "return r.top >= 0 && r.bottom <= innerHeight && r.width > 0 && r.height > 0;})()")

    def walk():
        result = {"host": sys.platform, "target": [width, height, scale], "cases": []}
        marker = "מִלַּתבְּדִיקָה"
        try:
            assert window.events.loaded.wait(90), "Native window did not load"
            wait("$('consent-dialog').open")
            result["viewport"] = fit()
            result["engine"] = js("navigator.userAgent")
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
                    click(f'input[name="print"][value="{case.get("print", "old")}"]')
                    click("#save-book")
                    wait("!state.busy && !$('book-dialog').open")
                    record["step"] = "read"
                    wait("!state.busy && state.view?.text && $('image').naturalWidth > 0 && "
                         "['heocr','heocr-n2'].every(id => state.view.readings.some(r => r.reader === id))", 135)
                    record["draft_seconds"] = round(time.monotonic() - started, 2)
                    record["readers"] = read("state.view.readings.map(({reader,status,reason,seconds}) => ({reader,status,reason,seconds}))")
                    record["lines"] = read("state.view.text.lines.map(line => line.kind).reduce((a,k) => (a[k]=(a[k]||0)+1,a),{})")
                    if record["draft_seconds"] > 25:
                        record["friction"].append("Initial wait exceeded 25 seconds")
                    if any(reader["status"] != "ok" for reader in record["readers"]):
                        record["friction"].append("An OCR reader returned no successful reading")
                    record["step"] = "correct"
                    body = "#lines :is(.line-text, .line-verse) .word:not(.unread)"
                    marked = f"{body}:is(.strong, .soft)"
                    click(marked if js(f"Boolean(document.querySelector({json.dumps(marked)}))") else body)
                    wait("state.editor?.mode === 'word'")
                    if not visible("#editor-input") or not visible("#editor-save"):
                        record["friction"].append("The correction or Save button opens below the visible window")
                    fill("editor-input", marker)
                    click("#editor-save")
                    wait(f"!state.busy && tokens().some(w => w.text === {json.dumps(marker)})")
                    record["step"] = "finish page"
                    before = js("state.page")
                    required = js("state.view.review.required")
                    if required:
                        record["friction"].append(f"{required} places require an individual ink decision before Finish")
                    else:
                        click("#done")
                        wait(f"$('finish-dialog').open || state.page !== {json.dumps(before)}")
                        if js("$('finish-dialog').open"):
                            click('#finish-dialog button[value="finish"]')
                        wait(f"!state.busy && state.page !== {json.dumps(before)}")
                        record["first_page_done"] = True
                    record["step"] = "export Word"
                    click("#book-menu summary")
                    click("#export")
                    wait("$('export-dialog').open")
                    click("#save-export")
                    wait("!$('export-path').hidden && $('export-path').textContent.endsWith('.docx')", 90)
                    with zipfile.ZipFile(target) as docx:
                        document = ElementTree.fromstring(docx.read("word/document.xml"))
                        contents = unicodedata.normalize("NFC", "".join(document.itertext()))
                        assert unicodedata.normalize("NFC", marker) in contents, "Saved correction is absent from Word"
                        record["word"] = True
                    click("#close-export")
                    record["step"] = "reopen"
                    resume = js("state.page")
                    click("#book-menu summary")
                    click("#library")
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
                finally:
                    # Always close only the test book. The user's desktop and files are outside this profile.
                    if js("Boolean(state.book)"):
                        js("document.querySelector('dialog[open]')?.close()")
                        wait("!state.busy")
                        click("#book-menu summary")
                        click("#library")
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
