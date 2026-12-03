from itertools import permutations

from heocr_proofreader.deciding import decide, split_pasted
from heocr_proofreader.editing import apply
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


def drafts(first, later, *changes):
    """The draft of heocr alone, the proofreader's changes, and the page after Gemini has answered too."""
    heocr, gemini = reading_from_text(first, 'heocr', 'heocr'), reading_from_text(later, 'gemini', 'gemini')
    text = decide('p', {'heocr': heocr}, 'unknown', Weights())
    for change in changes:
        text = apply(text, {**change, 'line': text.lines[change['line']].id} if change.get('line') is not None else change)
    return text, decide('p', {'heocr': heocr, 'gemini': gemini}, 'unknown', Weights(), text)


FULL = 'אחד שני שלישי\nרביעי חמישי שישי\nשביעי שמיני תשיעי\nעשירי ואחרון'


def test_a_line_put_in_by_hand_is_not_there_twice_after_a_late_reading():
    for typed in ('רביעי חמישי שישי', 'רביעי חמישי שישו', 'רביעי חמשי שישי'):
        _, text = drafts('אחד שני שלישי\nשביעי שמיני תשיעי\nעשירי ואחרון', FULL, {'do': 'insert_line', 'line': 0, 'where': 'below', 'text': typed})
        assert [x.text for x in text.lines] == ['אחד שני שלישי', typed, 'שביעי שמיני תשיעי', 'עשירי ואחרון']
        assert all(t.by == 'user' and t.choices and not t.mark for t in text.lines[1].tokens)
        assert text.reader_family_count == 2


def test_a_late_reading_brings_the_words_that_nobody_had():
    _, text = drafts('אחד שני שלישי\nעשירי ואחרון', FULL, {'do': 'insert_line', 'line': 0, 'where': 'below', 'text': 'רביעי חמישי שישי'})
    assert text.text.split() == FULL.split() and all(t.mark for t in text.tokens() if t.text in ('שביעי', 'שמיני', 'תשיעי'))
    _, text = drafts('', FULL, {'do': 'insert_line', 'line': None, 'where': 'below', 'text': 'רביעי חמישי שישי'})
    assert text.text == FULL


def test_split_and_joined_lines_stay_so_and_still_show_the_late_differences():
    text, _ = drafts('אחד שני שלישי רביעי\nחמישי שישי', '')
    change = {'do': 'split_line', 'line': 0, 'after': text.lines[0].tokens[1].id}
    _, text = drafts('אחד שני שלישי רביעי\nחמישי שישי', 'אחד שני שלישו רביעי\nחמישי שישי', change)
    assert [len(x.tokens) for x in text.lines] == [2, 2, 2]
    assert text.lines[1].tokens[0].mark and text.lines[1].tokens[0].why == 'letters'
    _, text = drafts('אחד שני\nשלישי רביעי', 'אחד שני\nחדש שלישי רביעי', {'do': 'join_line', 'line': 0})
    assert [x.text.split() for x in text.lines] == [['אחד', 'שני', 'חדש', 'שלישי', 'רביעי']]


def test_what_the_proofreader_did_survives_late_readings_of_the_made_up_book():
    import random
    for seed in range(60):
        rnd = random.Random(seed)
        page = rnd.choice(PAGES)
        order = [(r, canned(r, page)) for r in ('heocr', 'heocr-n2', 'gemini', 'claude') if (MADEUP / 'readings' / r / f'{page}.json').is_file()]
        order = [(r, reading) for r, reading in order if reading.status == 'ok']
        rnd.shuffle(order)
        have = dict(order[:1])
        text = decide(page, have, 'old', Weights())
        for name, reading in order[1:] + [(None, None)]:
            for _ in range(3):
                line = rnd.choice(text.lines)
                change = rnd.choice([{'do': 'insert_line', 'where': rnd.choice(('above', 'below')), 'text': f'שורה {rnd.random()} ביד'},
                                     {'do': 'join_line'}, {'do': 'split_line', 'after': rnd.choice(line.tokens).id}])
                try:
                    text = apply(text, {**change, 'line': line.id})
                except Exception as error:
                    assert str(getattr(error, 'code', '')) == 'bad_change', error
            if name is None:
                break
            mine = [(t.id, t.text) for t in text.tokens() if t.by == 'user']
            cuts = [line.id for line in text.lines]
            have[name] = reading
            text = decide(page, have, 'old', Weights(), text)
            assert [(t.id, t.text) for t in text.tokens() if t.by == 'user'] == mine
            assert len({t.id for t in text.tokens()}) == len(list(text.tokens())) and len({x.id for x in text.lines}) == len(text.lines)
            assert [x.id for x in text.lines if x.id in cuts] == [i for i in cuts if i in {x.id for x in text.lines}]

