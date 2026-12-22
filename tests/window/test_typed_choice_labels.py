"""Beside a typed transcription the word editor calls its two sides "typed" and "print"."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = (Path(__file__).parents[2] / "src/heocr_proofreader/window/ui/proofreader.js").read_text(encoding="utf-8")
STRINGS = json.loads((Path(__file__).parents[2] / "src/heocr_proofreader/window/ui/strings.json").read_text(encoding="utf-8"))


def test_the_labels_and_the_settings_row_are_there():
    assert "readerLabel(id, choices)" in SOURCE and 'id="settings-review-small"' in (
        Path(__file__).parents[2] / "src/heocr_proofreader/window/ui/index.html").read_text(encoding="utf-8")
    for lang in ("he", "en"):
        assert {"typedChoice", "printChoice", "reviewSmall", "reviewSmallAfter", "transcription_small"} <= set(STRINGS[lang])
        assert "(" in STRINGS[lang]["reviewSmallAfter"]  # the default is marked as one


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the label rule")
def test_typed_and_print_only_beside_a_transcription():
    rule = SOURCE[SOURCE.index("function readerLabel("):SOURCE.index("function drawChoices(")]
    cases = [
        ([["transcript"], ["heocr-n2", "heocr"]], ["typedChoice", "printChoice", "printChoice"]),
        ([["heocr"], ["gemini"]], ["heocr", "gemini"]),
        ([["transcript"], ["gemini"]], ["typedChoice", "gemini"]),
    ]
    script = rule + f"""
const cases = {json.dumps(cases)};
const wrong = cases.filter(([readers, want]) => {{
  const choices = readers.map(ids => ({{readers: ids}}));
  return JSON.stringify(readers.flat().map(id => readerLabel(id, choices))) !== JSON.stringify(want);
}});
if (wrong.length) {{ console.error(JSON.stringify(wrong)); process.exitCode = 1; }}
"""
    subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", check=True, timeout=10)
