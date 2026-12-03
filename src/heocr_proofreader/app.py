"""The app's start: the network guard, then the window. ``HEOCR_PROOFREADER_SMOKE=<folder>`` runs the packaged app's test instead."""

from __future__ import annotations

import os
import subprocess
import sys

from heocr_proofreader import net
from heocr_proofreader.settings import Settings


def hide_child_consoles() -> None:
    """On Windows a GUI app's console children each open a window; heocr runs Tesseract many times a page."""
    if sys.platform != "win32" or getattr(subprocess, "_heocr_hidden", False):
        return
    real_init = subprocess.Popen.__init__

    def __init__(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        return real_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = __init__
    subprocess._heocr_hidden = True


def quiet_onnxruntime() -> None:
    """Switch off the trace events Microsoft's onnxruntime builds emit on Windows, before any model is loaded."""
    if sys.platform == "win32":
        import onnxruntime

        onnxruntime.disable_telemetry_events()


def main() -> None:
    net.install()
    hide_child_consoles()
    quiet_onnxruntime()
    if smoke := os.environ.get("HEOCR_PROOFREADER_SMOKE"):
        from heocr_proofreader.smoke import run

        sys.exit(run(smoke))

    from heocr_proofreader import window

    window.run(Settings.read())


if __name__ == "__main__":
    main()
