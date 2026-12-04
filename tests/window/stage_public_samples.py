"""Fetch only the eight approved Proofreader trial excerpts at their checked Git blobs."""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

REVISION = "99c49202c71d1b943b34c0827fb1d533cdd73f29"
BASE = f"https://raw.githubusercontent.com/HeOCR/heocr.github.io/{REVISION}/assets/proofreader"
BLOBS = {
    "01-bayamim-hahem.pdf": "9e6a87506488c844dde5fde3ed722e1addb1a1aa",
    "02-mishpahat-luria.pdf": "ccf97f2af88f320a628a05bfad7a5e7cdda85dcb",
    "03-hadibuk.pdf": "3f06eed8178fe4f7039f4cf38d3d29fd1b631367",
    "04-shirei-yeshurun.pdf": "010b7e845a4b609b6d555f6540b9569a78cfe577",
    "05-hadaat-vehamavet.pdf": "50eab5151b722601cfc021631556e9f361ceef68",
    "06-perahim.pdf": "e34480fd667f70fe8b47327f01615ce305ed3ced",
    "07-hamevaser.pdf": "4bba408bae0c5d5524f923d23112050b0d0179d8",
    "08-hapodeh-umatsil.pdf": "92ca1152ae94e8208b7dc97ffbe11d819e568e27",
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
out.joinpath("samples.json").write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")
