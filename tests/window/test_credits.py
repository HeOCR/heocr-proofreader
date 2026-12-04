import json

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api, UI
from heocr_proofreader.window.credits import catalog


def test_credits_use_the_bundled_records(tmp_path):
    resources = tmp_path / "resources"
    models = resources / "models"
    licences = resources / "licenses"
    models.mkdir(parents=True)
    licences.mkdir()
    (models / "models.json").write_text(json.dumps({
        "files": {"modern": {"name": "Sample reader", "licence": "Apache-2.0", "doi": "10.0000/example"},
                  "pointed": {"name": "Reader without a notice", "licence": "Apache-2.0"}},
        "n2": {"repo": "example/reader", "revision": "abc123456", "licence": "Apache-2.0"},
    }), encoding="utf-8")
    (licences / "heocr-model-modern-NOTICE.txt").write_text("Sample print notice.", encoding="utf-8")
    (licences / "heocr-model-n2-NOTICE.txt").write_text("Sample line-reader notice.", encoding="utf-8")
    (licences / "heocr-model-n2-CREDITS.txt").write_text(
        "Articles, CC BY 4.0:\n  Example Author. An invented article. https://example.invalid/article\n",
        encoding="utf-8",
    )
    (resources / "THIRD_PARTY_LICENSES.md").write_text(
        "| Component | Version | Licence | Notes |\n|---|---|---|---|\n"
        "| Example library | 2.1 | MIT | Example package |\n", encoding="utf-8",
    )
    (resources / "LICENSE").write_text("Sample app licence.", encoding="utf-8")

    data, links = catalog(resources, UI)
    assert [model["name"] for model in data["readers"]] == ["Sample reader", "HeOCR n2"]
    assert data["readers"][1]["version"] == "abc1234"
    article, = data["texts"]["papers"]
    assert article["name"] == "Example Author. An invented article."
    assert article["licence"] == "CC-BY-4.0"
    assert links[article["link"]] == "https://example.invalid/article"
    assert not data["texts"]["donated"]
    assert data["software"][0]["licence"] == "MIT"
    assert len(data["fonts"]) == 4 and all(font["version"] for font in data["fonts"])
    assert data["documents"]["Apache-2.0"]["HeOCR Proofreader"]["text"] == "Sample app licence."


def test_credit_links_only_open_displayed_targets(tmp_path, monkeypatch):
    url = "https://example.invalid/credits"
    opened = []
    monkeypatch.setattr("heocr_proofreader.window.catalog", lambda: ({"app": {"link": 0}}, (url,)))
    monkeypatch.setattr("heocr_proofreader.window.webbrowser.open",
                        lambda address, **kwargs: opened.append(address) or True)
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    assert api.open_credit_link(0) == {"error": "bad_change"}
    assert api.credits() == {"app": {"link": 0}}
    for invalid in (True, -1, 1, url):
        assert api.open_credit_link(invalid) == {"error": "bad_change"}
    assert opened == []
    assert api.open_credit_link(0) is None
    assert opened == [url]
    api._closing.set()
    assert api.open_credit_link(0) == {"error": "bad_change"}
