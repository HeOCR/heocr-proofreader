import json

from heocr_proofreader import donation
from heocr_proofreader.settings import CONSENT_VERSION, Settings, app_folder
from heocr_proofreader.window import UI, Api


def test_settings_only_show_a_yes_for_the_current_consent_version():
    settings = Settings(consent="yes", consent_version=CONSENT_VERSION - 1)
    api = Api(settings)
    assert api.preferences()["consent"] == "unasked"
    assert settings.consent_version < CONSENT_VERSION

    assert api.preference("consent", "yes")["consent"] == "yes"
    assert Settings.read().consent_version == CONSENT_VERSION
    assert Api(Settings(consent="no", consent_version=0)).preferences()["consent"] == "no"


def test_a_yes_given_in_beta_32_still_holds_after_the_sentence_about_codes_was_corrected():
    """beta.32 saved version 4. The sentence was corrected without a new version: nobody is asked again, and sending goes on."""
    app_folder().mkdir(parents=True, exist_ok=True)
    (app_folder() / "settings.json").write_text(json.dumps({"consent": "yes", "consent_version": 4}), encoding="utf-8")
    settings = Settings.read()
    shown = Api(settings).preferences()
    assert shown["consent"] == "yes" and shown["reask_consent"] is False
    assert donation._consented(settings)


def test_the_consent_names_every_code_a_page_carries():
    strings = json.loads((UI / "strings.json").read_text(encoding="utf-8"))
    assert "שלושה קודים אקראיים: לעמוד, לספר ולהתקנה הזאת" in strings["he"]["consentCopy"]
    assert "three random codes: one for the page, one for the book and one for this installation" in strings["en"]["consentCopy"]
