"""Package a signed Briefcase app with the Proofreader disk image layout."""
from pathlib import Path
import re
import sys
from unittest.mock import patch

BACKGROUND = Path(__file__).resolve().parents[1] / "icons/installer/dmg-background.png"


def disk_image(settings: dict) -> dict:
    """Replace Briefcase's geometry while retaining its files and volume icon."""
    bundle, = settings["files"]
    name = Path(bundle).name
    if name != "HeOCR Proofreader.app" or settings["symlinks"].get("Applications") != "/Applications":
        raise ValueError("Expected the Proofreader app and the Applications link")
    return {
        **settings,
        "background": str(BACKGROUND),
        "window_rect": ((160, 120), (660, 400)),
        "icon_locations": {name: (180, 190), "Applications": (480, 190)},
        "icon_size": 104,
        "hide_extensions": [name],
    }


def check_layout(volume: Path) -> None:
    """Verify the finished disk image's Finder metadata on the macOS runner."""
    from ds_store import DSStore

    app = "HeOCR Proofreader.app"
    settings = disk_image({"files": [app], "symlinks": {"Applications": "/Applications"}})
    (x, y), (width, height) = settings["window_rect"]
    with DSStore.open(str(volume / ".DS_Store"), "r") as store:
        window = store["."]["bwsp"]
        icons = store["."]["icvp"]
        if tuple(map(int, re.findall(r"-?\d+", window["WindowBounds"]))) != (x, y, width, height):
            raise ValueError("Unexpected Finder window bounds")
        if icons["backgroundType"] != 2 or icons["iconSize"] != settings["icon_size"]:
            raise ValueError("Expected the artwork and custom icon size")
        for name, point in settings["icon_locations"].items():
            if store[name]["Iloc"] != point:
                raise ValueError(f"Unexpected position for {name}")
    if not (volume / ".background.tiff").is_file() or (volume / "Applications").readlink() != Path("/Applications"):
        raise ValueError("The disk image is missing the Retina artwork or Applications link")


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--check-layout":
        check_layout(Path(sys.argv[2]))
        return 0

    import dmgbuild
    from briefcase.__main__ import main as briefcase

    build = dmgbuild.build_dmg

    def branded(*args, settings, **kwargs):
        return build(*args, settings=disk_image(settings), **kwargs)

    # Briefcase 0.4.7 delegates the image layout to dmgbuild. Keep Briefcase in
    # charge of signing and notarization and apply the layout only in this CLI.
    with patch.object(dmgbuild, "build_dmg", branded), patch.object(
        sys, "argv", [sys.argv[0], "package", "macOS", "-a", "heocr_proofreader", *sys.argv[1:]]
    ):
        return briefcase()


if __name__ == "__main__":
    raise SystemExit(main())
