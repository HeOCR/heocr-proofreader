import tomllib
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api

ROOT = Path(__file__).resolve().parents[2]


def test_installer_assets_and_mac_display_name():
    with (ROOT / "pyproject.toml").open("rb") as source:
        app = tomllib.load(source)["tool"]["briefcase"]["app"]["heocr_proofreader"]
    assert app["macOS"]["info"]["CFBundleDisplayName"] == app["formal_name"]
    assert app["macOS"]["info"]["CFBundleName"] == app["formal_name"]
    assert (ROOT / f'{app["icon"]}.icns').read_bytes().startswith(b"icns")
    for asset, size in (("installer_banner", (493, 58)), ("installer_background", (493, 312))):
        with Image.open(ROOT / f'{app["windows"][asset]}.bmp') as bitmap:
            assert bitmap.format == "BMP" and bitmap.size == size and bitmap.mode == "RGB"


def test_native_title_follows_open_rename_and_library(tmp_path, monkeypatch):
    monkeypatch.setattr(Api, "_make_session", lambda *_: SimpleNamespace(
        book_view=lambda count=True: {"id": "invented", "title": "ספר ניסוי", "pages": []},
        set_book=lambda **changes: changes,
    ))
    titles = []
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "position.json")
    api._window = SimpleNamespace(set_title=titles.append)
    api._open(Store.create(tmp_path, "ספר ניסוי"))
    api.call("set_book", {"title": "כותרת חדשה"})
    api.library()
    assert titles == ["\u2068ספר ניסוי\u2069 · HeOCR Proofreader",
                      "\u2068כותרת חדשה\u2069 · HeOCR Proofreader", "HeOCR Proofreader"]
