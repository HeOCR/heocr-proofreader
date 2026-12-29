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


def test_send_only_typed_text_and_shown_details_over_one_connection(monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace

    calls = []

    class Connection:
        def __init__(self, host, port, timeout, context):
            assert isinstance(context, report.truststore.SSLContext)
            assert (host, port, timeout) == ("donate.heocr.org", 443, 10)

        def request(self, method, path, body, headers):
            assert (method, path) == ("POST", "/v1/report")
            assert headers["User-Agent"] == "HeOCR-Proofreader"
            assert headers["Content-Type"] == "application/json"
            calls.append(json.loads(body))

        def getresponse(self):
            return SimpleNamespace(status=201, read=lambda n: b'{"number":"ABC123ABC123"}')

        def close(self):
            pass

    monkeypatch.setattr(report.secrets, "token_hex", lambda n: "abc123abc123" + "0" * 20)
    monkeypatch.setattr(report.http.client, "HTTPSConnection", Connection)
    api = Api(Settings(library=str(tmp_path / "invented-book")), position_file=tmp_path / "position.json")
    assert api.send_report(" דוגמה ", "reader@example.org") == "ABC123ABC123"
    assert calls == [dict(report.details(), id="abc123abc123" + "0" * 20, message="דוגמה", email="reader@example.org")]
    assert api.send_report("  ", "") is None
    assert api.send_report("x" * 4001, "") is None
    assert len(calls) == 1
    with api._reporting:
        assert api.send_report("example", "") is None
    assert len(calls) == 1


@pytest.mark.parametrize("failure", [OSError(), TimeoutError(), 429, 302, 503])
def test_problem_failure_no_retry(monkeypatch, failure):
    from types import SimpleNamespace

    calls = []

    def post(method, path, body, headers):
        calls.append(1)
        assert b'"email"' not in body
        if isinstance(failure, Exception):
            raise failure

    connection = SimpleNamespace(request=post, getresponse=lambda: SimpleNamespace(status=failure), close=lambda: None)
    monkeypatch.setattr(report.http.client, "HTTPSConnection", lambda *a, **kw: connection)
    assert report.Sender().send("counter missing", "") is None
    assert len(calls) == 1


@pytest.mark.parametrize("language", ["he", "en"])
def test_report_gmail_opens_same_short_template(language):
    mail = parse_qs(urlsplit(report.letter(language)).query)
    url = report.gmail(language)
    assert url.startswith("https://mail.google.com/mail/?") and len(url) < 2000
    assert parse_qs(urlsplit(url).query) == {
        "view": ["cm"], "fs": ["1"], "to": [report.EMAIL], "su": mail["subject"], "body": mail["body"],
    }


def test_retry_keeps_the_id_until_the_draft_changes_or_the_receipt_arrives(monkeypatch):
    import json
    import re

    requests = []

    def post(body):
        data = json.loads(body)
        requests.append(data)
        assert re.fullmatch("[a-f0-9]{32}", data["id"])
        if len(requests) == 1:
            return "INVALID"
        if len(requests) >= 4:
            return data["id"][:12].upper()
        return None

    monkeypatch.setattr(report, "_post", post)
    sender = report.Sender()
    assert sender.send("First", "") is None
    assert sender.send(" First ", "") is None
    assert requests[0] == requests[1]
    assert sender.send("Second", "") is None
    assert sender.send("Second", "reader@example.org")
    assert sender.send("Second", "reader@example.org")
    assert len({r["id"] for r in requests}) == 4
