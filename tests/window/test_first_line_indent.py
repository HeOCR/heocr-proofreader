"""The first line of a page stands in like any other line that opens a paragraph: the window's own script, on a stand-in page."""

import json
import shutil
import subprocess

import pytest

from window.test_library_cloud import HARNESS, UI

TEST = r"""
    async ({opensParagraph}) => {
  const line = (id, paragraph, kind = "text") => ({id, paragraph, kind});
  const opens = (list, continuation) => list.map((_, index) => opensParagraph({continuation}, list, index));
  const body = [line("a", 0), line("b", 0), line("c", 1)];
  assert.deepEqual(opens(body, {line: "a", joins: false}), [true, false, true]);
  assert.deepEqual(opens(body, {line: "a", joins: true}), [false, false, true]);
  assert.deepEqual(opens(body, null), [true, false, true]);  // the first page of a book
  const headed = [line("head", 0, "running_head"), line("a", 1), line("b", 1)];
  assert.deepEqual(opens(headed, {line: "a", joins: true}), [false, false, false]);
  assert.deepEqual(opens(headed, {line: "a", joins: false}), [false, true, false]);
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_the_first_line_of_a_page_is_indented_unless_it_goes_on_from_the_page_before():
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("reader-notice.js", "band.js", "pictures.js", "differences.js", "proofreader.js", "credits.js"))
    page = HARNESS[:HARNESS.index("    async ({state}) => {")]
    assert page.count("test({state})") == 1
    page = page.replace("test({state})", "test({opensParagraph})")
    harness = (page + TEST).replace("STRINGS_JSON", (UI / "strings.json").read_text(encoding="utf-8")).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
