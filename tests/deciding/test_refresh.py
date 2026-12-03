from itertools import permutations

from heocr_proofreader.deciding import decide, split_pasted
from heocr_proofreader.model import Note, Token, Weights, reading_from_text
from support import MADEUP, PAGES, canned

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
        line.kind, line.by, line.starts, line.note = 'heading', 'user', True, '*'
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
            assert (retained.kind, retained.by, retained.starts, retained.note) == ('heading', 'user', True, '*')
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


def test_madeup_book_layout_is_independent_of_reader_arrival():
    names = ('heocr', 'heocr-n2', 'gemini', 'claude')
    pasted = split_pasted(
        (MADEUP / 'pasted-book.txt').read_text(encoding='utf-8'),
        [(page, canned('heocr-n2', page)) for page in PAGES],
    )
    assert set(pasted.pages) == set(PAGES)
    saw_kinds = set()
    for page in PAGES:
        readers = {name: canned(name, page) for name in names}
        readers['gemini-pasted'] = reading_from_text(pasted.pages[page], 'gemini-pasted', 'gemini', page=page)
        weights = Weights()
        complete = decide(page, readers, 'old', weights)
        expected = [(line.kind, line.paragraph, line.text, line.note) for line in complete.lines]
        saw_kinds.update(line.kind for line in complete.lines)
        for order in permutations(readers):
            active = {}
            current = None
            for reader in order:
                active[reader] = readers[reader]
                current = decide(page, active, 'old', weights, current)
            assert [(line.kind, line.paragraph, line.text, line.note) for line in current.lines] == expected, (page, order)
    assert {'heading', 'verse', 'footnote'} <= saw_kinds


def test_refresh_renumbers_reader_paragraphs_with_user_overrides():
    local = reading_from_text('פרח\n\nעלה\nגבעול\n\nשורש', 'heocr', 'heocr')
    remote = reading_from_text('פרח\nעלה\nגבעול\nשורש', 'gemini', 'gemini')
    current = decide('p', {'gemini': remote}, 'unknown', Weights())
    current.lines[1].starts = False
    current.lines[2].starts = True
    ids = [line.id for line in current.lines]
    for _ in range(2):
        current = decide('p', {'heocr': local, 'gemini': remote}, 'unknown', Weights(), current)
        assert [line.id for line in current.lines] == ids
        assert [line.starts for line in current.lines] == [None, False, True, None]
        assert [line.paragraph for line in current.lines] == [0, 0, 1, 2]


def test_refresh_prefers_a_user_line_when_the_reading_joins_lines():
    remote = reading_from_text('אחד שני שלישי\nכותרת', 'gemini', 'gemini')
    local = reading_from_text('אחד שני שלישי כותרת', 'heocr', 'heocr')
    current = decide('p', {'gemini': remote}, 'unknown', Weights())
    edited = current.lines[1]
    edited.kind, edited.by, edited.starts = 'heading', 'user', False

    refreshed = decide('p', {'gemini': remote, 'heocr': local}, 'unknown', Weights(), current)
    line, = refreshed.lines
    assert (line.id, line.kind, line.by, line.starts) == (edited.id, 'heading', 'user', False)
