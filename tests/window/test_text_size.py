from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api


def test_default_fit_and_explicit_sizes_survive_reopening():
    api = Api(Settings())
    assert api.preferences()["text_size"] == 0
    assert api.preference("text_size", 22)["text_size"] == 22
    assert Api(Settings.read()).preferences()["text_size"] == 22
    assert api.preference("text_size", 14)["text_size"] == 14
    assert api.preference("text_size", 13) == {"error": "bad_change"}
    assert api.preference("text_size", 0)["text_size"] == 0
    assert Api(Settings.read()).preferences()["text_size"] == 0
