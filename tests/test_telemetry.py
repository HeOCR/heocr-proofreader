"""Exercise the package check even while the pinned runtime has no uploader."""

import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.prune_desktop_bundle import check_telemetry


def test_switch_precedes_runtime_import(tmp_path):
    packages = tmp_path / "app_packages"
    capi = packages / "onnxruntime" / "capi"
    capi.mkdir(parents=True)
    (capi / "runtime.so").write_bytes(b"native\0https://mobile.events.data.microsoft.com/")
    app = tmp_path / "app" / "heocr_proofreader"
    app.mkdir(parents=True)
    init = app / "__init__.py"
    shutil.copyfile(Path(__file__).parents[1] / "src" / "heocr_proofreader" / "__init__.py", init)
    check_telemetry(packages)
    init.write_text("import onnxruntime\n" + init.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(subprocess.CalledProcessError):
        check_telemetry(packages)
