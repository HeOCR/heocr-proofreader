"""The optional invitation has no effect on either consent or update settings."""

import json
import shutil
import subprocess

import pytest

from window.test_library_cloud import HARNESS, UI


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_only_one_whole_book_save_offers_the_terms_without_opening_them():
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in (
        "reader-notice.js", "band.js", "pictures.js", "differences.js", "proofreader.js", "credits.js"))
    page = HARNESS[:HARNESS.index("    async ({state}) => {")]
    page = page.replace('consent: "no"', 'consent: "unasked", offer_after_save: true')
    page += """
    async ({state}) => {
  await tick(50);
  assert.equal(state.consent, "unasked");
  assert.equal(element("#consent-dialog").open, false);
  assert.equal(calls.includes("new_version"), false);
  state.book = {pages:[{}, {}]};
  const invite = element("#donation-offer");
  invite.hidden = true;
  const save = () => element("#save-export").onclick();
  element("#export-kind").value = "ready";
  element("#export-first").valueAsNumber = 1;
  element("#export-last").valueAsNumber = 2;
  const result = {path:"copy.docx", undone:[], strong:0};
  answers.export_word = () => null;
  await save();
  answers.export_word = () => ({error:"export_cancelled"});
  await save();
  element("#export-last").valueAsNumber = 1;
  answers.export_word = () => result;
  await save();
  assert.ok(invite.hidden && !calls.includes("consent_seen"));
  element("#export-last").valueAsNumber = 2;
  await save();
  assert.equal(invite.hidden, false);
  assert.equal(element("#consent-dialog").open, false);
  element("#dismiss-offer").onclick();
  await save();
  assert.ok(invite.hidden);
  assert.equal(calls.filter(c => c === "consent_seen").length, 1);
  assert.equal(state.consent, "unasked");
  assert.ok(!calls.some(c => ["preference", "send_finished", "new_version"].includes(c)));
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""
    harness = page.replace("STRINGS_JSON", (UI / "strings.json").read_text(encoding="utf-8")).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
