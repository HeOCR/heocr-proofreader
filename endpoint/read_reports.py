"""List new report receipts, or print one report, via a private read-only rclone remote."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
import unicodedata

NUMBER = re.compile(r"[A-F0-9]{12}")


def read(command, *options, name=""):
    root = os.environ["HEOCR_REPORT_ROOT"]
    if not re.fullmatch(r"[\w-]+:[a-z0-9.-]+", root):
        raise ValueError()
    # Only a configured remote name and bucket, never inline credentials. Discard remote diagnostics.
    result = subprocess.run(
        ["rclone", command, f"{root}/reports/v1/{name}", "--user-agent", "research-crawler/1.0",
         "--retries", "1", "--low-level-retries", "1", "--ask-password=false", *options],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=90,
    )
    return json.loads(result.stdout)


def list_new(state):
    seen = set(json.loads(state.read_text("utf-8"))) if state.exists() else set()
    if not all(NUMBER.fullmatch(n) for n in seen):
        raise ValueError()
    entries = read("lsjson", "--files-only", "--no-mimetype")
    current = {}
    for item in entries:
        match = re.fullmatch(r"([0-9A-F]{12})\.json", item["Path"])
        if match:
            current[match[1]] = item["ModTime"]
    for number in sorted(current.keys() - seen, key=current.get):
        print(current[number], number)
    sys.stdout.flush()
    # A failed list or interrupted output must never advance the checkpoint.
    with NamedTemporaryFile("w", encoding="utf-8", dir=state.parent, delete=False) as tmp:
        json.dump(sorted(current), tmp)
    os.replace(tmp.name, state)


def show(number):
    if not NUMBER.fullmatch(number):
        raise ValueError()
    record = read("cat", "--count", "32768", name=number + ".json")
    if record["number"] != number:
        raise ValueError()
    for key in ("number", "received", "product", "version", "system", "processor", "email", "message"):
        if key in record:
            # Reports are untrusted. Keep Hebrew readable but escape terminal controls and direction overrides.
            value = json.dumps(record[key], ensure_ascii=False)
            print(key, "".join(c if unicodedata.category(c)[0] != "C" else ascii(c)[1:-1] for c in value))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--new", type=Path, metavar="PRIVATE_STATE_FILE")
    action.add_argument("--show", metavar="NUMBER")
    args = parser.parse_args()
    try:
        if args.new is not None:
            list_new(args.new)
        else:
            show(args.show.upper())
    except Exception:  # No exception text: an underlying client might include account details.
        print("Could not read reports. Check the number, private state and remote access.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
