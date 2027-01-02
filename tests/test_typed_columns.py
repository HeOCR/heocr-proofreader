"""A typed page over short columns and full-width text, all invented."""

from threading import Event

from PIL import Image
import pytest

from heocr_proofreader import deciding, editing, imported
from heocr_proofreader.layout_columns import crosses_columns
from heocr_proofreader.model import Line, Note, Reading, Weights, Word, dump
from heocr_proofreader.reading._coverage import _rebuild_bands
from support import PAGES, open_madeup


def row(s, x, y, end):
    return Line([Word(w) for w in s.split()], box=(x, y, end, y + .021))


def printed(order):
    lines, bands = [], []
    y = .10
    for section in order:
        if section in ('C', 'T'):
            starts = [.54, .08] if section == 'C' else [.68, .38, .08]
            for col, x in enumerate(starts):
                label = ('מגדל', 'חצר', 'נחל')[col]
                for i, word in enumerate('אחד שניים שלושה ארבעה חמישה ששה'.split()):
                    if i == 5 and col == len(starts) - 1:
                        break
                    lines.append(row(f'{label} {word} עומד כאן', x, y + .03 * i, x + (.38 if section == 'C' else .24) + i * .002))
            bands.extend((.08, y + .03 * i, .92, y + .03 * i + .021) for i in range(5))
            bands.append((starts[0], y + .15, .92, y + .171))
            y += .24
        else:
            for s in (['כך נכתב בלוח שעל הקיר', 'ועד הבית'] if section == 'Q' else
                      ['מן השביל רואים את הרחוב ואת הגינה'] * 8):
                line = row(s, .25, y, .92)
                lines.append(line)
                bands.append(line.box)
                y += .03
            y += .06
    return lines, bands


@pytest.mark.parametrize('order', ['CW', 'WC', 'CQW', 'TW', 'CC', 'WW'])
def test_recovery_keeps_the_printed_lines_and_only_the_real_difference(order):
    lines, bands = printed(order)
    original = dump(Reading('heocr', 'heocr', lines=lines))
    typed = ' '.join(line.text for line in lines).replace('עומד', 'יושב', 1)
    with Image.new('L', (600, 800), 255) as image:
        _rebuild_bands(image, lines, bands, lambda crops: [''] * len(crops), Event())
    read = Reading('heocr', 'heocr', lines=lines)
    assert dump(read) == original
    draft = deciding.decide('p', {'heocr': read}, 'old', Weights())
    laid = imported.apply(draft, typed)
    expected = [line.text for line in lines]
    if 'יושב' in typed:
        first = next(i for i, line in enumerate(expected) if 'עומד' in line)
        expected[first] = expected[first].replace('עומד', 'יושב', 1)
    assert [line.text for line in laid.lines] == expected
    assert [t.text for t in laid.tokens() if t.mark] == (['יושב'] if 'יושב' in typed else [])


def former(lines):
    joined = [row(lines[i].text + ' ' + lines[6 + i].text, .08, lines[i].box[1], .92) for i in range(5)]
    return joined + [lines[5]] + lines[11:]


@pytest.mark.parametrize('reader', ['heocr', 'heocr-n2'])
def test_reread_one_reader_keeps_answers_on_a_previously_joined_page(tmp_path, reader):
    session = open_madeup(tmp_path, services=False, local=False)
    page = PAGES[0]
    try:
        lines, _ = printed('CW')
        typed = ' '.join(l.text for l in lines)
        session.store.save_transcription(typed, {page: typed})
        for name in ('heocr', 'heocr-n2'):
            session.store.save_reading(page, Reading(name, 'heocr', lines=former(lines)))
        session._draft(page)
        before = session.store.text(page)
        assert len(before.lines) == len(lines) - 5
        words = [t for t in before.tokens() if t.text]
        before = editing.apply(before, {'do': 'type', 'token': words[26].id, 'text': 'חלון'})
        before = editing.apply(before, {'do': 'delete', 'token': words[30].id})
        before = editing.apply(before, {'do': 'confirm', 'token': words[34].id})
        before = editing.apply(before, {'do': 'insert', 'after': words[33].id, 'text': 'בפנים'})
        before.notes.append(Note('note', 'לחזור', words[26].id))
        before.repeat_answers['pair'] = 'חלון'
        session.store.save_text(before)
        session._save(page, Reading(reader, 'heocr', lines=lines))
        after = session.store.text(page)
        assert [l.box for l in after.lines] == [l.box for l in session.store.readings(page)[reader].lines]
        assert after.lines[6].tokens[2].text == 'חלון'
        assert [t.text for t in after.tokens() if t.text] == [t.text for t in before.tokens() if t.text]
        assert [(t.id, t.text, t.settled_by) for t in after.tokens() if t.by == 'user'] == [
            (t.id, t.text, t.settled_by) for t in before.tokens() if t.by == 'user']
        assert after.notes == before.notes and after.repeat_answers == before.repeat_answers
        assert not any(t.mark for t in after.tokens())
        assert len({t.id for t in after.tokens()}) == len(list(after.tokens()))
        assert after.readings == [reader]
        other = 'heocr' if reader == 'heocr-n2' else 'heocr-n2'
        session._save(page, Reading(other, 'heocr', lines=lines))
        both = session.store.text(page)
        assert [l.text for l in both.lines] == [l.text for l in after.lines]
        assert not any(t.mark for t in both.tokens())
        assert both.notes == after.notes
        session.store.change_page(page, state="done")
        session._save(page, Reading(reader, 'heocr', lines=former(lines)))
        assert session.store.text(page) == both
    finally:
        session.close()


def test_gaps_in_a_partial_table_need_the_file_to_confirm_all_three_columns():
    lines, _ = printed('TW')
    columns = [lines[:6], lines[6:12], lines[12:17]]
    across = []
    for parts in zip(*(col[:3] for col in columns)):
        words = []
        for part in parts:
            x, y, right, bottom = part.box
            step = (right - x) / len(part.words)
            for i, word in enumerate(part.words):
                words.append(Word(word.text, box=(right - (i + 1) * step, y, right - i * step, bottom)))
        across.append(Line(words, box=(.08, parts[0].box[1], .92, parts[0].box[3])))
    table = across + [line for col in columns for line in col[3:]] + lines[17:]
    source = Reading('heocr', 'heocr', lines=table)
    original = dump(source)

    def with_file(rows):
        typed = ' '.join(l.text for l in rows)
        return imported.column_readings({'heocr': source}, typed)['heocr']

    assert with_file(table) is source
    assert [l.text for l in with_file(lines).lines] == [l.text for l in lines]
    assert dump(source) == original


def test_a_short_heading_below_both_columns_only_moves_on_two_confirmed_joins():
    lines, _ = printed('CQW')
    # The left column continues below the last right line.
    del lines[5]
    lines[4].words[-1].text = 'שם'
    lines[9].box = (.08, .25, .46, .271)
    wrong = lines[:5] + lines[10:12] + lines[5:10] + lines[12:]
    source = Reading('heocr', 'heocr', lines=wrong)
    assert imported.column_readings({'r': source}, ' '.join(l.text for l in wrong))['r'] is source
    right = imported.column_readings({'r': source}, ' '.join(l.text for l in lines))['r']
    assert right.lines == lines


def test_reading_down_an_ordinary_page_in_pieces_still_retries_each_row():
    lines, bands = printed('CW')
    pieces = [lines[i] for n in range(5) for i in (n, n + 6)] + [lines[5]] + lines[11:]
    with Image.new('L', (600, 800), 255) as image:
        assert _rebuild_bands(image, pieces, bands, lambda crops: [''] * len(crops), Event())
    assert len(pieces) == len(bands)


def test_changed_file_or_hand_set_layout_does_not_transfer_answers():
    lines, _ = printed('CW')
    typed = ' '.join(l.text for l in lines)

    def lay(rows, file):
        read = Reading('heocr', 'heocr', lines=rows)
        return imported.apply(deciding.decide('p', {'heocr': read}, 'old', Weights()), file)

    before = lay(former(lines), typed)
    assert imported.restore_answers(before, lay(lines, typed + ' אחר')) is None
    before.shaped = True
    assert not imported.separated_readings(before, {'heocr': Reading('heocr', 'heocr', lines=lines)})


def test_an_answered_missing_word_does_not_get_a_second_question():
    lines, _ = printed('CW')
    typed = ' '.join(l.text for l in lines).replace('השביל ', '', 1)

    def lay(rows):
        r = Reading('heocr', 'heocr', lines=rows)
        return imported.apply(deciding.decide('p', {'heocr': r}, 'old', Weights()), typed)

    before = lay(former(lines))
    missing = next(t for t in before.tokens() if t.why == 'transcription_missing' and t.choices[1].text == 'השביל')
    answered = editing.apply(before, {'do': 'type', 'token': missing.id, 'text': 'השביל'})
    fixed = imported.restore_answers(answered, lay(lines))
    assert fixed and [l.text for l in fixed.lines] == [l.text for l in lines]
    assert not any(t.mark for t in fixed.tokens())


def test_a_left_column_starting_in_the_margin_still_counts_as_a_column():
    # The measured rows start where most of the page's text does. The left column of
    # the short columns at the top begins a little further out, as in some magazines.
    lines, bands = printed('CW')
    top = [band for band in bands if band[1] < .34]
    inset = [(.12, b, c, d) for _, b, c, d in top] + bands[len(top):]
    assert all(line.box[0] < .12 - .03 for line in lines[6:11])
    assert crosses_columns([line.box for line in lines], inset)
    original = dump(Reading('heocr', 'heocr', lines=lines))
    with Image.new('L', (600, 800), 255) as image:
        assert _rebuild_bands(image, lines, inset, lambda crops: [''] * len(crops), Event()) == []
    assert dump(Reading('heocr', 'heocr', lines=lines)) == original
    typed = ' '.join(line.text for line in lines)
    laid = imported.apply(deciding.decide('p', {'heocr': Reading('heocr', 'heocr', lines=lines)}, 'old', Weights()), typed)
    assert [line.text for line in laid.lines] == [line.text for line in lines]
    assert not [t for t in laid.tokens() if t.mark]


def test_one_column_with_a_hanging_first_letter_is_not_two_columns():
    # Pieces of one row, read right to left, are never a second run down the page.
    lines = [row('מן השביל רואים את הרחוב', .40, .10 + .03 * i, .92) for i in range(6)]
    lines += [row('ואת הגינה שליד הבית', .08, .10 + .03 * i, .36) for i in range(6)]
    lines.sort(key=lambda line: (line.box[1], -line.box[2]))
    bands = [(.12, line.box[1], .92, line.box[3]) for line in lines[::2]]
    assert not crosses_columns([line.box for line in lines], bands)


def test_a_narrow_column_a_little_past_the_row_still_counts_as_a_column():
    # Short columns only a little wider than the minimum, whose left ends stand just past the row.
    lines = []
    for i in range(5):
        y = .10 + .03 * i
        lines.append(row('מגדל עומד כאן', .70, y, .84))
    for i in range(5):
        y = .10 + .03 * i
        lines.append(row('חצר עומדת שם', .50, y, .64))
    lines += [row('מן השביל רואים את הרחוב ואת הגינה', .25, .30 + .03 * i, .92) for i in range(8)]
    bands = [(.53, .10 + .03 * i, .92, .121 + .03 * i) for i in range(5)] + [line.box for line in lines[10:]]
    assert all((line.box[2] - line.box[0]) * .8 > min(line.box[2], .92) - max(line.box[0], .53) for line in lines[5:10])
    assert crosses_columns([line.box for line in lines], bands)
