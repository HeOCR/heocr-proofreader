"""Fetch only the eight approved Proofreader trial excerpts at their checked Git blobs."""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

REVISION = "6c35d7bb5fc6a719a47ab31ef4f9ee148851e6a8"
BASE = f"https://raw.githubusercontent.com/HeOCR/heocr.github.io/{REVISION}/assets/proofreader"
BLOBS = {
    "01-bayamim-hahem.pdf": "9e6a87506488c844dde5fde3ed722e1addb1a1aa",
    "02-mishpahat-luria.pdf": "ccf97f2af88f320a628a05bfad7a5e7cdda85dcb",
    "03-hadibuk.pdf": "3f06eed8178fe4f7039f4cf38d3d29fd1b631367",
    "04-shirei-yeshurun.pdf": "010b7e845a4b609b6d555f6540b9569a78cfe577",
    "05-hadaat-vehamavet.pdf": "50eab5151b722601cfc021631556e9f361ceef68",
    "06-perahim.pdf": "506a13d625946579988f8e15dc0b82cdcc7bc1d5",
    "07-hamevaser.pdf": "65a62081a3f1755f587cf3c6899e2e9cf5770b9e",
    "08-hapodeh-umatsil.pdf": "f14da37869535bf49c0f64be8b4feb0469bcbfe4",
}


def read(path):
    with urllib.request.urlopen(f"{BASE}/{path}", timeout=35) as response:
        return response.read()


out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
samples = json.loads(read("samples.json"))
if {case["file"] for case in samples} != BLOBS.keys() or len(samples) != len(BLOBS):
    raise ValueError("The sample manifest is not the eight approved files")
for case in samples:
    file = case["file"]
    data = read(f"samples/{file}")
    header = f"blob {len(data)}\0".encode()
    if hashlib.sha1(header + data, usedforsecurity=False).hexdigest() != BLOBS[file]:
        raise ValueError(f"Approved Git blob mismatch for {file}")
    out.joinpath(file).write_bytes(data)
    case["print"] = "pointed" if file[:2] in {"04", "05", "06"} else "old"
out.joinpath("samples.json").write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")
