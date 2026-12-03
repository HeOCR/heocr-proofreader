from types import SimpleNamespace

from heocr_proofreader import editing
from heocr_proofreader.deciding._review import SlotEvidence, review_features, review_strength, set_review_priorities
from heocr_proofreader.model import Choice, Page, PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import parts


def test_review_strength_has_no_page_quota_and_keeps_the_niqqud_group():
    words = [Token(f"w{i}", "השער", mark="strong", why="letters", review_cause="letters") for i in range(300)]
    points = [Token(f"p{i}", "שָׁם", mark="strong", why="points", review_cause="points") for i in range(3)]
    metre = [Token("m1", "˘", mark="strong"), Token("m2", "–", mark="strong")]
    dash = Token("d", "–", mark="strong", review_cause="punctuation")
    text = PageText("p", [TextLine("a", words + points + [dash]), TextLine("b", metre)])
    rates = {('letters',): (5, 20), ('punctuation',): (2, 20)}
    set_review_priorities(text, 'old', {}, rates)
    assert all(token.mark == 'strong' for token in words)
    assert [token.mark for token in points] == ["soft"] * 3
    assert [token.mark for token in metre] == ["", ""]
    assert [token.text for token in metre] == ["˘", "–"]
    assert dash.mark == "soft"
    actions = editing.review_groups(text)
    assert len(actions["strong"]) == 300 and len(actions["soft"]) == 2
    assert set(sum(actions["strong"] + actions["soft"], [])) == {
        token.id for token in words + points + [dash]
    }


def test_sparse_reader_pattern_uses_supported_broader_kind():
    features = ('letters', 'old', 'gemini', ('body',))
    specific = ('letters', 'old', 'gemini', 'body')
    rates = {specific: (0, 14), ('letters', 'old'): (4, 16)}
    assert review_strength(features, rates, '') == 'strong'
    rates[specific] = (1, 15)
    assert review_strength(features, rates, '') == 'soft'
    rates[specific] = (0, 15)
    assert review_strength(features, rates, 'strong') == ''


def test_review_evidence_identifies_adjacent_omission_and_letter_pair():
    gap = Token('gap', 'הסירה', [Choice('הסירה', ['gemini']), Choice('', ['heocr-n2'])],
                'strong', 'missing', review_cause='omission')
    neighbour = Token('near', 'קטנה', [Choice('הסירה', ['heocr-n2']), Choice('קטנה', ['gemini'])])
    letters = _word('letter', first='הדר', second='הדד')
    text = PageText('p', [TextLine('l', [gap, neighbour, letters])])
    features = {t.id: f for t, f in review_features(text, 'old', {'gap': SlotEvidence(margin=27, ink=True)})}
    assert {'absent:heocr-n2', 'shift', 'n2:lt35'} <= set(features['gap'][3])
    assert 'pair:דר' in features['letter'][3]


def _word(token, first="הסירה", second="הטירה", mark="strong"):
    return Token(token, first, [Choice(first, ["gemini"]), Choice(second, ["heocr"])], mark, "letters")


def test_repeats_apply_across_pages_and_undo_restores_the_untouched_draft(tmp_path):
    store = Store.create(tmp_path, "ספר מומצא")
    store.change_book(pages=["p1", "p2"])
    for page in ("p1", "p2"):
        store.save_page(Page(page, state="ready"))
        store.save_text(PageText(page, [TextLine("l", [_word("t1"), _word("t2"), _word("t3", second="השירה")])]))
    quiet = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    session = Session(store, Settings(), parts=quiet)
    try:
        assert session.page_view("p1")["review_groups"]["strong"] == [["t1", "t2"], ["t3"]]
        session.edit("p1", {"do": "choose", "token": "t1", "choice": 1})
        words = session.page_view("p2")["text"]["lines"][0]["tokens"]
        assert [(word["text"], word["review_source"]) for word in words] == [
            ("הטירה", "p1"), ("הטירה", "p1"), ("הסירה", None),
        ]
        assert next(store.text("p2").tokens()).text == "הסירה"
        session.edit("p2", {"do": "type", "token": "t2", "text": "העגלה"})
        session.edit("p1", {"do": "undo"})
        words = session.page_view("p2")["text"]["lines"][0]["tokens"]
        assert [word["text"] for word in words] == ["הסירה", "העגלה", "הסירה"]
        assert words[0]["mark"] == "strong" and words[1]["by"] == "user"
    finally:
        session.close()


def test_confirm_rest_is_one_undo_step_and_can_take_only_points(tmp_path):
    store = Store.create(tmp_path, "ספר מומצא")
    store.change_book(pages=["p"])
    store.save_page(Page("p", state="ready"))
    tokens = [Token("a", "בָּהּ", mark="soft", why="points"), Token("b", "פֹּה", mark="soft", why="points"),
              _word("c", mark="soft"), _word("d")]
    store.save_text(PageText("p", [TextLine("l", tokens)]))
    session = Session(store, Settings(), parts=parts(services=False, reading=SimpleNamespace(local_readers=lambda: [])))
    try:
        assert session.page_view("p")["review_groups"]["soft"] == [["a", "b"], ["c"]]
        session.edit("p", {"do": "confirm_rest", "kind": "points"})
        assert [t.mark for t in store.text("p").tokens()] == ["", "", "soft", "strong"]
        session.edit("p", {"do": "confirm_rest"})
        assert [t.mark for t in store.text("p").tokens()] == ["", "", "", "strong"]
        session.edit("p", {"do": "undo"})
        assert [t.mark for t in store.text("p").tokens()] == ["", "", "soft", "strong"]
        session.edit("p", {"do": "undo"})
        assert [t.mark for t in store.text("p").tokens()] == ["soft", "soft", "soft", "strong"]
    finally:
        session.close()
