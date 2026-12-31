"""Exercise an installed app with an invented three-page PDF in the hidden test window."""

from __future__ import annotations

import json
import os
import threading
import time
import traceback
import zipfile
from pathlib import Path


def make_pdf(scans: Path, target: Path) -> None:
    from PIL import Image

    with Image.open(scans / "1.png") as spread, Image.open(scans / "2.png") as page:
        width, height = spread.size
        right = spread.crop((width // 2, 0, width, height)).convert("RGB")
        left = spread.crop((0, 0, width // 2, height)).convert("RGB")
        with target.open("xb") as stream:
            right.save(stream, "PDF", resolution=150, save_all=True, append_images=[left, page.convert("RGB")])



def limit_windows_memory() -> int:
    """Put the test app and its children under an 8 GiB job memory limit."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("process_count", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("basic", BasicLimits), ("io_counts", ctypes.c_uint64 * 6),
            ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    limits = ExtendedLimits()
    limits.job_memory = 8 * 1024**3
    limits.basic.flags = 0x2200  # job memory and terminate children when the job closes
    job = kernel.CreateJobObjectW(None, None)
    if (not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise ctypes.WinError(ctypes.get_last_error())
    return limits.job_memory


def watch(window, target: Path, folder: Path) -> None:
    import webview

    memory_limit = limit_windows_memory() if os.name == "nt" else None
    source = folder / "ספר בדיקה.pdf"
    exported = folder / "יצוא לבדיקה.docx"
    make_pdf(folder / "scans", source)

    def pick(dialog_type, **_options):
        if dialog_type == webview.FileDialog.OPEN:
            return [str(source)]
        if dialog_type == webview.FileDialog.SAVE:
            return [str(exported)]
        raise AssertionError("unexpected file picker")

    window.create_file_dialog = pick

    def walk() -> None:
        pages = []
        step = "first launch"

        def js(script: str):
            return window.evaluate_js(script)

        def wait(condition: str, seconds: int = 45) -> None:
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                if js(condition):
                    return
                time.sleep(.2)
            status = js("JSON.stringify({page: state.page, status: $('status').textContent, "
                        "readers: state.view?.readings, words: tokens().length})")
            raise AssertionError(f"{step} did not finish: {status}")

        def click(selector: str) -> None:
            wait("!state.busy")
            assert js(f"(() => {{const node = document.querySelector({json.dumps(selector)}); "
                      "if (!node || node.disabled || !node.getClientRects().length) return false; "
                      "node.click(); return true;})()"), selector

        try:
            assert window.events.loaded.wait(90), "the installed window did not load"
            wait("!state.busy && !libraryMessage && $('welcome-open').getClientRects().length && "
                 "!document.querySelector('dialog[open]') && state.consent === 'unasked'")
            step = "opening the PDF"
            click("#welcome-open")
            wait("state.book?.pages.length === 3 && !state.busy && !$('book-dialog').open", 90)
            for index in range(3):
                step = f"reading page {index + 1}"
                if index:
                    click("#next-page")
                wait(f"!state.busy && state.page === state.book.pages[{index}].id && state.view?.page.id === state.page && "
                     "$('image').naturalWidth > 0 && "
                     "tokens().length > 5 && ['heocr', 'heocr-n2'].every(id => "
                     "state.view.readings.some(item => item.reader === id && item.status === 'ok'))", 210)
                pages.append(json.loads(js("JSON.stringify({id: state.page, words: tokens().length, "
                                           "readers: Object.fromEntries(state.view.readings.map(item => "
                                           "[item.reader, item.seconds]))})")))
            step = "typing a correction"
            click("#lines .line-text .word:not(.unread), #lines .line-verse .word:not(.unread)")
            wait("state.editor?.mode === 'word'")
            text = "מילתבדיקה"
            js(f"$('editor-input').value = {json.dumps(text)}; "
               "$('editor-input').dispatchEvent(new Event('input', {bubbles: true}));")
            click("#editor-save")
            wait(f"tokens().some(word => word.text === {json.dumps(text)})")
            step = "saving Word"
            click("#book-menu summary")
            click("#export")
            wait("$('export-dialog').open")
            click("#save-export")
            wait("!$('export-path').hidden && $('export-path').textContent.endsWith('.docx')")
            with zipfile.ZipFile(exported) as book:
                assert text in book.read("word/document.xml").decode("utf-8"), "missing edited word"
            wait("!$('donation-offer').hidden && state.consent === 'unasked'")
            click("#dismiss-offer")
            step = "saving Word in the Ben-Yehuda format"
            exported.unlink()
            js("$('export-kind').value = 'by'; $('export-kind').dispatchEvent(new Event('change'));")
            click("#save-export")
            until = time.monotonic() + 60
            while not exported.exists() and time.monotonic() < until:
                time.sleep(.2)
            if not exported.exists():
                shown = js("$('export-result').textContent + ' ' + $('export-dialog').querySelector('.dialog-status').textContent")
                raise AssertionError(f"no Ben-Yehuda file: {shown}")
            wait("!state.busy && !$('export-result').classList.contains('problem')")
            with zipfile.ZipFile(exported) as book:
                assert text in book.read("word/document.xml").decode("utf-8"), "missing edited word (Ben-Yehuda)"
                assert "Narkisim" in book.read("word/styles.xml").decode("utf-8"), "not the Ben-Yehuda file"
            wait("!state.exporting && $('donation-offer').hidden && state.consent === 'unasked'")
            result = {"ok": True, "pages": pages, "appMemoryLimitBytes": memory_limit}
        except Exception:
            result = {"ok": False, "step": step, "pages": pages, "problem": traceback.format_exc()}
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
        os._exit(0 if result["ok"] else 1)

    threading.Thread(target=walk, daemon=True).start()
