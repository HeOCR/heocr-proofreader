import base64
import hashlib
import inspect
import json
import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import UI, Api, page_html


def test_only_expected_bridge_methods_are_public():
    assert {name for name, _ in inspect.getmembers(Api) if not name.startswith("_")} == {
        "library", "open_book", "new_book", "call", "scan", "updates", "key", "preferences", "preference",
        "donation_status", "send_finished", "retry_donation", "donation_pages", "consent_seen", "import_reference", "import_transcription",
        "export_word", "export_text", "reveal_export", "credits", "open_credit_link", "paste_word", "remember", "page_summaries", "search",
        "new_version", "open_updates",
    }


def test_open_scan_edit_and_close_without_calling_js(tmp_path, monkeypatch):
    from support import SCANS, all_read, parts, wait_for
    from heocr_proofreader.workflow import Session

    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    api = Api(Settings(library=str(tmp_path)))
    target = tmp_path / "fixture.docx"
    commands = []
    monkeypatch.setattr("heocr_proofreader.window.subprocess.Popen", lambda command, **_kwargs: commands.append(command))
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: str(target) if mode == 30 else tuple(map(str, SCANS)))
    # A fake desktop window with no JavaScript evaluation or native dependency.
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    try:
        book = api.new_book()
        page = book["pages"][0]["id"]
        entry, = api.library()
        assert api.open_book("../elsewhere") == {"error": "unreadable"}
        assert api.open_book(entry["id"])["id"] == book["id"]
        wait_for(lambda: all_read(api._session, 2))
        assert api.call("set_book", {"instructions": "נוסח לדוגמה", "print": "old"})["print"] == "old"
        assert api.call("set_book", {"pages": []}) == {"error": "bad_change"}
        assert api.call("set_book", {"cap_usd": -1}) == {"error": "bad_change"}
        assert api.call("set_book", {"families": ["gemini"], "cap_usd": 3})["families"] == ["heocr", "gemini"]
        assert api.call("read_again", page, "../../elsewhere") == {"error": "bad_change"}
        assert api.key("unrecognised", "status") == {"error": "bad_change"}
        assert api.call("show", page)["page"]["id"] == page
        assert api.scan(page).startswith("data:image/jpeg;base64,")
        assert api.call("close") == {"error": "bad_change"}
        assert api.call("export", "outside.docx") == {"error": "bad_change"}
        assert api.call("show", "unknown") == {"error": "bad_change"}
        assert api.call("set_split", 0, .4, 0) == ["p0001r", "p0001l"]
        wait_for(lambda: all_read(api._session, 2))
        view = api.call("edit", page, {"do": "note", "token": None, "text": "הערה לדוגמה"})
        assert view["undo"] and view["text"]["notes"][0]["text"] == "הערה לדוגמה"
        assert api.call("done", page) == "p0001l"
        assert api.call("completion") == {"pages": 3, "donated": 0}
        assert api.reveal_export() == {"error": "file_missing"}
        report = api.export_word()
        assert report["path"] == str(target)
        assert api.reveal_export() is None
        assert len(commands) == 1 and str(target if sys.platform in ("darwin", "win32") else target.parent) in commands[0][-1]
        assert report["pages"] == 3
        assert report["undone"] == ["p0001l", "p0002"]
        assert isinstance(report["strong"], int)
        with zipfile.ZipFile(target) as saved:
            assert "word/document.xml" in saved.namelist()
        target.unlink()
        assert api.reveal_export() == {"error": "file_missing"}
        api._event(api._generation, "page", {"page": page})
        api._event(api._generation, "page", {"page": page})
        assert api.updates().count({"name": "page", "page": page}) == 1
    finally:
        api._stop()
    api._event(api._generation - 1, "page", {"page": page})
    assert api.updates() == []


def test_consent_stays_unasked_until_an_explicit_choice(tmp_path, monkeypatch):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path))
    settings = Settings.read()
    api = Api(settings)
    assert api.preferences()["consent"] == "unasked"
    api._begin_close()
    api._stop()
    assert not (tmp_path / "settings.json").exists()
    assert Settings.read().consent == "unasked"

    api = Api(settings)
    assert api.preference("consent", True) == {"error": "bad_change"}
    assert api.preference("consent", "no")["consent"] == "no"
    assert Settings.read().consent == "no"
    assert api.preference("consent", "yes")["consent"] == "yes"
    assert Settings.read().consent == settings.consent == "yes"


def test_window_restores_layout_preferences(tmp_path, monkeypatch):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path))
    Settings(language="en", text_size=34).save()
    api = Api(Settings.read())
    assert api.preferences()["scan_share"] == 46
    assert api.preference("scan_share", 76) == {"error": "bad_change"}
    assert api.preference("scan_share", 63)["scan_share"] == 63
    assert api.preference("text_size", 36)["text_size"] == 36
    reopened = Api(Settings.read())
    assert reopened.preferences() == {
        "language": "en", "text_size": 36, "consent": "unasked", "reask_consent": False, "scan_share": 63,
        "text_face": "frank", "updates": "unasked",
    }


def test_html_is_self_contained():
    html = page_html()
    script, = re.findall(r"<script>(.*?)</script>", html, re.S)
    script_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert "default-src 'none'" in html
    assert "connect-src" not in html
    assert f"'sha256-{script_hash}'" in html
    fonts = list((UI / "fonts").glob("*.woff2"))
    assert fonts
    assert html.count("data:font/woff2;base64,") == len(fonts)
    for family in ("Noto Sans Hebrew", "JetBrains Mono", "Frank Ruhl Libre", "Noto Serif Hebrew"):
        assert f'font-family: "{family}"' in html
    assert '<symbol id="icon-undo"' in html
    assert '<use href="#icon-undo"/>' in html


def test_strings_cover_ui_and_architecture_codes_in_both_languages():
    he, en = (json.loads((UI / "strings.json").read_text(encoding="utf-8"))[lang] for lang in ("he", "en"))
    assert he.keys() == en.keys()
    for key in he:
        assert he[key].strip() and en[key].strip()
        assert set(re.findall(r"\{\w+\}", he[key])) == set(re.findall(r"\{\w+\}", en[key]))
    arch = Path(__file__).resolve().parents[2] / "docs" / "ARCHITECTURE.md"
    codes = arch.read_text(encoding="utf-8").split("### Codes", 1)[1].split("## The network", 1)[0]
    for row in codes.splitlines():
        if row.startswith("|"):
            assert set(re.findall(r"`([a-z_]+)`", row.split("|")[1])) <= he.keys()
    template = (UI / "index.html").read_text(encoding="utf-8")
    script = (UI / "proofreader.js").read_text(encoding="utf-8")
    assert set(re.findall(r'data-(?:t|title|label|alt)="(\w+)"', template)) <= he.keys()
    assert set(re.findall(r'\b(?:t|status)\("(\w+)"', script)) <= he.keys()
