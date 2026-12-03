from heocr_proofreader.settings import CONSENT_VERSION, Settings
from heocr_proofreader.window import Api


def test_settings_only_show_a_yes_for_the_current_consent_version():
    settings = Settings(consent="yes", consent_version=CONSENT_VERSION - 1)
    api = Api(settings)
    assert api.preferences()["consent"] == "unasked"
    assert settings.consent_version < CONSENT_VERSION

    assert api.preference("consent", "yes")["consent"] == "yes"
    assert Settings.read().consent_version == CONSENT_VERSION
    assert Api(Settings(consent="no", consent_version=0)).preferences()["consent"] == "no"
