"""Pages of a book that is not known to be in the public domain go to an outside service only after the person said so."""

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import open_madeup

ASKED = {"error": "rights_question"}


@pytest.fixture
def window(tmp_path):
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    api._session = open_madeup(tmp_path, services=False)
    yield api
    with api._lock:
        api._stop()


def families(api):
    return api._session.store.book().families


@pytest.mark.parametrize("domain", ["unknown", "no"])
def test_a_service_is_switched_on_only_after_the_question(window, domain):
    window.call("set_book", {"public_domain": domain})
    assert window.call("set_book", {"families": ["heocr", "gemini"]}) == ASKED
    assert families(window) == ["heocr"]
    window.call("set_book", {"families": ["heocr", "gemini"], "rights_ok": True})
    assert families(window) == ["heocr", "gemini"]
    window.call("set_book", {"cap_usd": 2})  # answered: not asked again for something else
    assert window.call("set_book", {"families": ["heocr", "gemini", "claude"]}) == ASKED  # another service is another question
    window.call("set_book", {"families": ["heocr"]})
    assert families(window) == ["heocr"]


def test_a_changed_answer_asks_again_while_a_service_is_on(window):
    window.call("set_book", {"public_domain": "yes", "families": ["heocr", "gemini"]})
    assert families(window) == ["heocr", "gemini"]  # public domain: no question
    assert window.call("set_book", {"public_domain": "no"}) == ASKED
    assert window._session.store.book().public_domain == "yes"
    window.call("set_book", {"public_domain": "no", "families": ["heocr"]})
    assert (window._session.store.book().public_domain, families(window)) == ("no", ["heocr"])
