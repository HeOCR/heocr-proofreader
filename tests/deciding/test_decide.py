from heocr_proofreader.deciding import decide
from heocr_proofreader.model import Weights, reading_from_text
from support import PAGES, canned


def reading(reader, family, text):
    return reading_from_text(text, reader, family)


def test_empty_and_single():
    assert list(decide('p', {}, 'unknown', Weights()).tokens()) == []
    one = reading('gemini', 'gemini', 'אחד שני')
    assert decide('p', {'gemini': one}, 'unknown', Weights()).text == 'אחד שני'


def test_printing_error_is_a_marked_choice_with_a_place():
    readers = {r: canned(r, PAGES[1]) for r in ('heocr', 'heocr-n2', 'gemini')}
    result = decide(PAGES[1], readers, 'old', Weights())
    token = next(t for t in result.tokens() if any(c.text == 'והגדןל' for c in t.choices))
    assert token.mark and token.box
    assert all(t.text in {c.text for c in t.choices} for t in result.tokens())


def test_alignment_tracks_insertions_and_line_breaks():
    readers = {'heocr': reading('heocr', 'heocr', 'אחד שני\nשלישי'),
               'gemini': reading('gemini', 'gemini', 'אחד נוסף שני שלישי')}
    result = decide('p', readers, 'unknown', Weights())
    assert result.text.replace('\n', ' ') == 'אחד נוסף שני שלישי'
    assert next(t for t in result.tokens() if t.text == 'נוסף').mark


def test_every_arrival_order_keeps_user_words_and_ids():
    from itertools import permutations
    from heocr_proofreader.model import Note, Token

    readers = {r: canned(r, PAGES[0]) for r in ('heocr', 'heocr-n2', 'gemini', 'claude')}
    for order in permutations(readers):
        seen = {}
        first = readers[order[0]]
        seen[first.reader] = first
        current = decide(PAGES[0], seen, 'old', Weights())
        token = next(current.tokens())
        token.text, token.by = 'מילהשלי', 'user'
        current.lines[0].tokens.insert(1, Token('added', 'נוסףשלי', by='user'))
        current.lines[0].kind = 'heading'
        current.lines[0].paragraph = 17
        current.notes = [Note('note', 'בדיקה', token.id)]
        original_id = token.id
        for name in order[1:]:
            seen[name] = readers[name]
            current = decide(PAGES[0], seen, 'old', Weights(), current)
            found = {t.id: t for t in current.tokens()}
            assert found[original_id].text == 'מילהשלי'
            assert found['added'].text == 'נוסףשלי'
            assert len(found) == len(list(current.tokens()))
            assert current.notes[0].token == original_id
            assert current.lines[0].kind == 'heading' and current.lines[0].paragraph == 17
