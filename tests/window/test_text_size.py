from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api


def test_default_fit_and_explicit_sizes_survive_reopening():
    api = Api(Settings())
    assert api.preferences()["text_size"] == 18
    assert Api(Settings(text_size=22)).preferences()["text_size"] == 0
    assert api.preference("text_size", 22)["text_size"] == 22
    assert Api(Settings.read()).preferences()["text_size"] == 22
    assert api.preference("text_size", 11)["text_size"] == 11
    assert api.preference("text_size", 10) == {"error": "bad_change"}
    assert api.preference("text_size", 0)["text_size"] == 0
    assert Api(Settings.read()).preferences()["text_size"] == 0



def test_transcription_face_persists_and_rejects_unknown_values():
    api = Api(Settings.read())
    assert api.preferences()["text_face"] == "frank"
    assert api.preference("text_face", "system") == {"error": "bad_change"}
    assert api.preference("text_face", "noto")["text_face"] == "noto"
    assert Api(Settings.read()).preferences()["text_face"] == "noto"
