"""An opt-in review with invented ink only."""

from dataclasses import replace

from PIL import Image, ImageDraw

from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.window.stains import measure, prompts
from support import open_madeup


def printed(mark=170):
    image = Image.new('L', (500, 720), 245)
    pen = ImageDraw.Draw(image)
    lines = []
    for i, y in enumerate(range(70, 681, 50)):
        for x in range(40, 451, 15):
            pen.rectangle((x, y, x + 7, y + 12), fill=25)
        lines.append(TextLine(str(i), [Token(str(i), 'מילים על דף נייר')],
                              box=(.08, y / 720, .92, (y + 13) / 720)))
    pen.ellipse((240, 145, 247, 152), fill=mark)
    lines.insert(2, TextLine('dot', [Token('spot', '.')], box=(.48, 145 / 720, .496, 153 / 720)))
    return image, lines


def test_isolated_mark_needs_a_print_profile_and_low_contrast():
    image, lines = printed()
    faint = measure(image, lines)
    dark = measure(*printed(25))
    assert not list(prompts([faint, dark] * 11))
    assert list(prompts([faint, dark] * 12)) == [(i, 'spot') for i in range(0, 24, 2)]
    lines[2].tokens[0].by = 'user'
    assert not measure(image, lines).candidates
    assert measure(image, lines[:4]) is None


def test_margin_must_be_rare_on_this_side_and_not_count_itself():
    image, lines = printed()
    lines[2].box = (.01, 145 / 720, .026, 153 / 720)
    edge = measure(image, lines)
    plain = measure(image, lines[:2] + lines[3:])
    assert list(prompts([edge] + [plain] * 23)) == [(0, 'spot')]
    assert not list(prompts([edge, plain] * 12))


def test_stains_keep_delete_undo_finished_pages_and_stale_actions(tmp_path):
    session = open_madeup(tmp_path, local=False, services=False)
    api = Api(Settings(), position_file=tmp_path / 'position')
    api._session = session
    store = session.store
    original = store.page(store.book().pages[0])
    pages = [f'paper{i}' for i in range(24)]
    try:
        for i, page in enumerate(pages):
            image, lines = printed(170 if i < 4 else 25)
            if i == 1:
                lines[2].tokens[0].by = 'user'
            store.save_page(replace(original, id=page, state='done' if i == 0 else 'ready'))
            store.save_text(PageText(page, lines))
            image.save(store.scan(page), format='PNG')
        store.change_book(pages=pages)
        api._page_ids = tuple(pages)
        book = api._book_id = store.book().id
        before = [store.text(p) for p in pages]
        assert api.stains('other', 'start') == {'error': 'bad_change'}
        result = api.stains(book, 'start')
        while 'checked' in result:
            result = api.stains(book, 'batch', result['ticket'])
        assert result['count'] == 2 and result['number'] == 3
        assert result['crop'].startswith('data:image/png;base64,') and result['word'] == '.'
        next_place = api.stains(book, 'keep', result['ticket'])
        assert next_place['number'] == 4
        assert [store.text(p) for p in pages] == before
        assert api.stains(book, 'delete', result['ticket']) == {'error': 'stale_page'}
        end = api.stains(book, 'delete', next_place['ticket'])
        assert end['index'] == 2 and end['undo']
        assert store.text(pages[3]).lines[2].tokens[0].settled_by == 'deleted'
        back = api.stains(book, 'undo', end['ticket'])
        assert back['number'] == 4 and not back['undo']
        assert store.text(pages[3]).lines == before[3].lines
        store.change_page(pages[3], state='done')
        assert api.stains(book, 'delete', back['ticket']) == {'error': 'stale_page'}
        assert store.page(pages[3]).state == 'done' and store.text(pages[3]).lines == before[3].lines
        assert store.page(pages[0]).state == 'done' and store.text(pages[0]) == before[0]
    finally:
        api._stop()


def test_short_book_and_cancel_do_not_ask_for_a_decision(tmp_path):
    session = open_madeup(tmp_path, local=False, services=False)
    api = Api(Settings(), position_file=tmp_path / 'position')
    api._session = session
    store = session.store
    book = api._book_id = store.book().id
    api._page_ids = tuple(store.book().pages)
    try:
        first = api._page_ids[0]
        image, lines = printed()
        image.save(store.scan(first), format='PNG')
        store.save_text(PageText(first, lines))
        before = store.text(first)
        result = api.stains(book, 'start')
        assert result['empty'] == 'notEnoughPrint'
        assert api.stains(book, 'close', result['ticket']) == {}
        assert api.stains(book, 'delete', result['ticket']) == {'error': 'stale_page'}
        assert store.text(first) == before
        store.save_transcription('מילים', {first: 'מילים'})
        assert api.stains(book, 'start')['empty'] == 'noStainDraft'
    finally:
        api._stop()
