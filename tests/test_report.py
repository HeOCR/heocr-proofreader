"""Report a problem: a letter the person sends, with the version and the system and nothing of a book."""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from heocr_proofreader import __version__, report
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api


@pytest.mark.parametrize("language, ask", [("he", "נא לא לצרף מסמכים פרטיים."), ("en", "Please don't attach private documents.")])
def test_the_letter_holds_the_questions_the_version_and_the_system(language, ask):
    url = report.letter(language)
    parts = urlsplit(url)
    fields = parse_qs(parts.query, strict_parsing=True)
    assert (parts.scheme, parts.path, set(fields)) == ("mailto", report.EMAIL, {"subject", "body"})
    lines = fields["body"][0].split("\r\n")
    assert ask in lines and lines[-2:] == [f"HeOCR Proofreader {__version__}", report.system()]
    assert sum(line.endswith("?") for line in lines) == 3
    # The privacy page says what is filled in: the version, the system and the processor type. Another line here needs a change there.
    assert len([line for line in lines if line]) == 3 + 1 + 2
    assert "+" not in url and len(url) < 2000  # mail programs show a plus as it is; Windows cuts a long address


def test_the_window_opens_the_letter_and_puts_nothing_of_the_book_in_it(tmp_path, monkeypatch):
    library = tmp_path / "secret-library"
    api = Api(Settings(library=str(library)), position_file=tmp_path / "where.json")
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url, new=0: opened.append(url) or True)
    assert api.report_problem("mail") is None and api.report_problem("page") is None
    assert opened == [report.letter("he"), report.PAGE["he"]]
    assert "secret-library" not in "".join(opened) and str(tmp_path.name) not in "".join(opened)
    assert api.report_problem("anything") == {"error": "bad_change"}
    assert len(opened) == 2


def test_no_mail_program_is_said(tmp_path, monkeypatch):
    api = Api(Settings(), position_file=tmp_path / "where.json")
    monkeypatch.setattr("webbrowser.open", lambda url, new=0: False)
    assert api.report_problem("mail") == {"error": "reportMailFailed"}
