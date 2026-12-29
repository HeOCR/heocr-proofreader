#!/usr/bin/env python3
"""Make the built desktop app's Python packages ready to package.

1. Check that every package another one requires is there. pyproject.toml lists them all and pip resolves
   nothing (``--no-deps``), because onnxruntime asks for sympy, protobuf and others (about 80 MB) that only its
   conversion tools import. Those, ``UNUSED``, are the only ones that may be missing.
2. Remove what the app never loads: test fixtures, debug symbols, and the parts of onnxruntime and numpy
   that serve model authors and C developers. heocr uses onnxruntime only to run two small models on photos.
   onnxruntime's Python module is self-contained: the separate library beside it is for C programs. The packaged app's smoke test reads photos,
   so a part that turns out to be needed fails the build.
3. On Windows, put Microsoft's C++ runtime beside onnxruntime. Python for Windows brings ``vcruntime140.dll``
   but not ``msvcp140.dll``, which onnxruntime needs and a clean PC may not have.

The licence files of everything that stays are kept.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

# Required by onnxruntime, imported only by its conversion tools, and not installed.
UNUSED = {"sympy", "coloredlogs", "protobuf", "flatbuffers", "packaging"}
PATHS = (
    "PyObjCTest",
    "onnxruntime/quantization", "onnxruntime/tools", "onnxruntime/transformers", "onnxruntime/datasets", "onnxruntime/backend",
    "onnxruntime/capi/libonnxruntime*.dylib", "onnxruntime/capi/onnxruntime.dll",
    "numpy/f2py", "numpy/tests", "numpy/*/tests", "numpy/_core/include", "numpy/_core/lib", "numpy/random/lib",
    "numpy/_core/_*_tests*", "numpy/_core/_operand_flag_tests*", "numpy/**/*.pyi",
)
# The files onnxruntime's Windows library imports from the Visual C++ runtime.
VC_RUNTIME = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def size(path: Path) -> int:
    files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file() and not p.is_symlink()]
    return sum(p.stat().st_size for p in files)


def remove(path: Path) -> int:
    if not path.exists() and not path.is_symlink():
        return 0  # already gone with its folder
    freed = 0 if path.is_symlink() else size(path)
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()
    return freed


def vc_redist() -> Path:
    """The folder with Microsoft's redistributable C++ runtime, from the build machine's Visual Studio."""
    roots = [Path(os.environ[name]) for name in ("ProgramFiles", "ProgramFiles(x86)") if name in os.environ]
    found = sorted(p for root in roots for p in root.glob("Microsoft Visual Studio/*/*/VC/Redist/MSVC/*/x64/Microsoft.VC*.CRT"))
    if not found:
        sys.exit("no Visual C++ redistributable folder on this machine: the Windows app needs msvcp140.dll for photos")
    return found[-1]


def missing_requirements(packages: Path) -> list[str]:
    """``package needs other`` for each requirement on this platform that is not in the app."""
    from importlib.metadata import distributions

    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name

    found = {canonicalize_name(d.metadata["Name"]): d for d in distributions(path=[str(packages)])}
    missing = []
    for name, dist in sorted(found.items()):
        for text in dist.requires or []:
            need = Requirement(text)
            if need.marker and not need.marker.evaluate({"extra": ""}):
                continue
            other = canonicalize_name(need.name)
            if other in found:
                if not need.specifier.contains(found[other].version, prereleases=True):
                    missing.append(f"{name} needs {need}, the app has {found[other].version}")
            elif other not in UNUSED:
                missing.append(f"{name} needs {need}")
    return missing


def check_telemetry(packages: Path) -> None:
    """Check the bundled startup code without ever loading a runtime that could send events."""
    for lib in (packages / "onnxruntime").rglob("*"):
        if lib.suffix.lower() not in {".so", ".dylib", ".pyd", ".dll"}:
            continue
        if b"mobile.events.data.microsoft.com" in lib.read_bytes():
            # Only the app and standard library are visible. An early runtime import also fails.
            subprocess.run(
                [sys.executable, "-I", "-S", "-c",
                 "import os, sys; sys.path.insert(0, sys.argv[1]); import heocr_proofreader; "
                 "sys.exit(0 if os.environ.get('ORT_DISABLE_TELEMETRY') == '1' "
                 "else 'ONNX Runtime telemetry must be off before import')",
                 str(packages.parent / "app")],
                env={**os.environ, "ORT_DISABLE_TELEMETRY": "0"}, check=True,
            )
            return


def main(packages: Path) -> None:
    if packages.name != "app_packages" or not packages.is_dir():
        raise SystemExit(f"could not find Briefcase's app_packages at {packages}")
    if missing := missing_requirements(packages):
        sys.exit("pyproject.toml does not list everything the app needs:\n" + "\n".join(missing))
    before = size(packages)
    for pattern in PATHS:
        for path in sorted(packages.glob(pattern)):
            remove(path)
    for path in [*packages.rglob("*.dSYM"), *packages.rglob("*.pdb")]:
        remove(path)
    print(f"Removed {before - size(packages):,} bytes the app never loads; {size(packages):,} left")
    check_telemetry(packages)
    capi = packages / "onnxruntime" / "capi"
    if (capi / "onnxruntime_pybind11_state.pyd").is_file():
        source = vc_redist()
        for name in VC_RUNTIME:
            shutil.copy2(source / name, capi / name)
        print(f"Added the Visual C++ runtime from {source}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
