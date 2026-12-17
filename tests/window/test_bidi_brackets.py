"""Brackets around numbers keep their printed direction on a Hebrew page."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


SOURCE = (Path(__file__).parents[2] / "src/heocr_proofreader/window/ui/proofreader.js").read_text(encoding="utf-8")


def test_every_word_and_reading_sets_its_direction():
    # A <bdi> with no letter falls back to left-to-right and shows "125)" as "(125".
    assert not re.search(r'querySelector\("bdi"\)\.textContent\s*=', SOURCE)
    assert not re.search(r'el\("bdi",\s*[a-z]', SOURCE)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the direction rule")
def test_text_without_a_left_to_right_letter_reads_right_to_left():
    rule = SOURCE[SOURCE.index("const LTR_LETTER"):SOURCE.index("function bidiText")]
    cases = {
        "125)": "rtl", "²)": "rtl", "(3": "rtl", "(עמ'": "rtl", "שורות).": "rtl", "הבדוי²)": "rtl",
        "1925": "rtl", "□": "rtl", "": "rtl",
        "(p.": "auto", "Leipzig)": "auto", "ibid.": "auto",
    }
    script = rule + f"""
const cases = {json.dumps(cases, ensure_ascii=False)};
const wrong = Object.entries(cases).filter(([text, dir]) => textDir(text) !== dir);
if (wrong.length) {{ console.error(JSON.stringify(wrong)); process.exitCode = 1; }}
"""
    subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", check=True, timeout=10)
