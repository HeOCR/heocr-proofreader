from itertools import permutations

from heocr_proofreader.deciding import decide
from heocr_proofreader.model import Note, Token, Weights, reading_from_text

READERS = {
    reader: reading_from_text(text, reader, family)
    for reader, family, text in (
        ('claude', 'claude', 'פתיחה חדשה\nאחד שני שלישי\nרביעי חמישי'),
        ('gemini', 'gemini', 'אחד שני שלישי\nרביעי חמישי'),
        ('heocr-n2', 'heocr', 'אחד שני שלישי\nרביעי חמישי'),
        ('heocr', 'heocr', 'אחד שני שלישי\nרביעי חמישי'),
    )
}


def test_refresh_preserves_edits_and_ids_in_every_arrival_order():
    for order in permutations(READERS):
        available = {order[0]: READERS[order[0]]}
        current = decide('p', available, 'unknown', Weights())
        line = next(line for line in current.lines if line.text.startswith('אחד'))
        first, second, third = line.tokens
        first.text, first.by = 'עריכה שלי', 'user'
        second.text, second.by = '', 'user'
        line.tokens.insert(2, Token('inserted', 'תוספת', by='user'))
        line.kind, line.paragraph = 'heading', 7
        current.notes = [Note('note', 'לבדוק', second.id)]
        old_ids = first.id, second.id, third.id
        line_id = line.id

        for reader in order[1:]:
            available[reader] = READERS[reader]
            current = decide('p', available, 'unknown', Weights(), current)
            by_id = {token.id: token for token in current.tokens()}
            assert len(by_id) == len(list(current.tokens()))
            assert [by_id[i].text for i in old_ids] == ['עריכה שלי', '', 'שלישי']
            retained = next(line for line in current.lines if line.id == line_id)
            edited_ids = {*old_ids, 'inserted'}
            assert [t.id for t in retained.tokens if t.id in edited_ids] == [
                first.id, second.id, 'inserted', third.id,
            ]
            assert by_id['inserted'].text == 'תוספת'
            assert (retained.kind, retained.paragraph) == ('heading', 7)
            assert current.notes == [Note('note', 'לבדוק', second.id)]


def test_refresh_preserves_the_id_of_a_note_target_when_its_word_disappears():
    first = reading_from_text('אחד זמני שני', 'heocr', 'heocr')
    later = reading_from_text('אחד שני', 'gemini', 'gemini')
    current = decide('p', {'heocr': first}, 'unknown', Weights())
    target = current.lines[0].tokens[1].id
    current.notes.append(Note('note', 'לבדוק', target))
    result = decide('p', {'heocr': first, 'gemini': later}, 'unknown', Weights(), current)
    assert result.text == 'אחד שני'
    assert result.notes == current.notes
    assert any(t.id == target and not t.text for t in result.tokens())


def test_refresh_ignores_current_from_a_different_page():
    current = decide('old', {'heocr': READERS['heocr']}, 'unknown', Weights())
    current.notes.append(Note('note', 'לבדוק'))
    assert decide('new', {}, 'unknown', Weights(), current).notes == []
