"""⌘/Ctrl shortcuts work whatever keyboard layout is on: a Hebrew proofreader types with a Hebrew layout."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = (Path(__file__).parents[2] / "src/heocr_proofreader/window/ui/proofreader.js").read_text(encoding="utf-8")


def test_undo_and_find_go_by_the_key_not_by_its_letter():
    keyboard = SOURCE[SOURCE.index("function keyboard(event)"):SOURCE.index("const bookMenu")]
    assert 'shortcut(event, "z")' in keyboard
    assert 'shortcut(event, "f")' in keyboard
    # No ⌘/Ctrl letter test by event.key alone is left.
    assert not re.search(r'key(?:\.toLowerCase\(\))? === "[a-z]"', keyboard)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the shortcut rule")
def test_hebrew_layout_ctrl_z_counts_as_ctrl_z():
    rule = SOURCE[SOURCE.index("function shortcut("):SOURCE.index("function zoom(")]
    cases = [
        ({"ctrlKey": True, "key": "ז", "code": "KeyZ"}, "z", True),    # Windows, Hebrew layout
        ({"metaKey": True, "key": "ז", "code": "KeyZ"}, "z", True),    # Mac, Hebrew layout
        ({"ctrlKey": True, "key": "z", "code": "KeyZ"}, "z", True),
        ({"ctrlKey": True, "key": "z", "code": "KeyY"}, "z", True),    # German layout: Z sits where Y is
        ({"ctrlKey": True, "key": "כ", "code": "KeyF"}, "f", True),
        ({"key": "ז", "code": "KeyZ"}, "z", False),                    # typing the letter
        ({"ctrlKey": True, "altKey": True, "key": "ז", "code": "KeyZ"}, "z", False),  # AltGr
        ({"ctrlKey": True, "key": "x", "code": "KeyX"}, "z", False),
    ]
    script = rule + f"""
const cases = {json.dumps(cases, ensure_ascii=False)};
const wrong = cases.filter(([event, letter, want]) => {{
  const e = {{ctrlKey: false, metaKey: false, altKey: false, ...event}};
  return Boolean(shortcut(e, letter)) !== want;
}});
if (wrong.length) {{ console.error(JSON.stringify(wrong)); process.exitCode = 1; }}
"""
    subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", check=True, timeout=10)
