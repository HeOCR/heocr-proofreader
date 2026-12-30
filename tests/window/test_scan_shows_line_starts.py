"""A scan wider than its pane is moved so that the beginnings of the lines, at the right, show: the window's own script."""

import json
import shutil
import subprocess

import pytest

from window.test_library_cloud import HARNESS, UI

TEST = r"""
    async ({showLineStarts}) => {
  const scan = element("#scan"), frame = element("#image-frame");
  scan.clientWidth = 400; scan.clientLeft = 0;
  scan.getBoundingClientRect = () => ({left: 100, right: 500, width: 400});
  const place = (left, width, right) => {
    scan.scrollLeft = 0;
    frame.getBoundingClientRect = () => ({left, right: left + width, width});
    showLineStarts(right);
    return scan.scrollLeft;
  };
  assert.equal(place(100, 700, .8), 168);   // the lines end 560 px into the image: 160 px outside, and a little air
  assert.equal(place(-200, 700, .8), -132);  // left too far to the side by the page before
  assert.equal(place(100, 700, 1), 300);    // never past the edge of the image
  assert.equal(place(150, 300, .8), 0);     // the whole image shows
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_the_beginnings_of_the_lines_are_in_view():
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("reader-notice.js", "band.js", "pictures.js", "differences.js", "proofreader.js", "credits.js"))
    page = HARNESS[:HARNESS.index("    async ({state}) => {")]
    assert page.count("test({state})") == 1
    page = page.replace("test({state})", "test({showLineStarts})")
    harness = (page + TEST).replace("STRINGS_JSON", (UI / "strings.json").read_text(encoding="utf-8")).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
