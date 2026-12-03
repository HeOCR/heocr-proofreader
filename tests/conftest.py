import pytest


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """The app's own files (settings, what waits to be donated) in a folder of the test's own."""
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path / "app-home"))
