import importlib.util
from pathlib import Path
import struct


def test_approved_dmg_layout_keeps_the_app_and_applications_link():
    script = Path(__file__).resolve().parents[2] / "scripts/package_mac.py"
    spec = importlib.util.spec_from_file_location("package_mac", script)
    packager = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packager)
    name = "HeOCR Proofreader.app"
    files = [f"build/{name}"]
    links = {"Applications": "/Applications"}
    layout = packager.disk_image({"files": files, "symlinks": links, "icon": "app.icns"})

    assert layout["files"] == files and layout["symlinks"] == links
    assert layout["icon"] == "app.icns"
    assert layout["window_rect"][1] == (660, 400)
    assert layout["icon_locations"] == {name: (180, 190), "Applications": (480, 190)}
    assert layout["icon_size"] == 104
    background = Path(layout["background"])
    for file, size in [(background, (660, 400)), (background.with_name("dmg-background@2x.png"), (1320, 800))]:
        header = file.read_bytes()[:24]
        assert header[12:16] == b"IHDR" and struct.unpack(">II", header[16:24]) == size
