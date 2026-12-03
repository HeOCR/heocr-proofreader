"""Offline OCR coverage trial. Run with PYTHONPATH=src and an OFL Hebrew font."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
from threading import Event
from unicodedata import combining

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from heocr_proofreader import intake, net, reading
from heocr_proofreader.model import Line, Word
from heocr_proofreader.parts import PageJob
from heocr_proofreader.reading._coverage import recover

WORDS = ('רוּחַ צְלוּלָה בַּחוֹף סִירָה קְטַנָּה אוֹר שָׁקֵט בַּלַּיְלָה '
         'גֶּשֶׁם מִתְחַת לַגֶּשֶׁר מִכְתָּב בַּכִּיס שַׁעַר פָּתוּחַ').split()


def plain(text):
    return ''.join(char for char in text if char.isalpha())


def visual(text):
    clusters = []
    for char in text:
        if combining(char) and clusters:
            clusters[-1] += char
        else:
            clusters.append(char)
    return ''.join(reversed(clusters))


def made_page(path, index, font):
    """Draw exact per-line ink bounds before applying deterministic paper damage."""
    rng = random.Random(index)
    width, height = 960, 1280
    truth = []
    page = Image.new('L', (width, height), rng.randrange(225, 248))
    draw = ImageDraw.Draw(page)
    fonts = {size: ImageFont.truetype(font, size) for size in (19, 23, 30, 35)}

    def line(x, y, size, count, mark=''):
        words = rng.sample(WORDS, count)
        text = ' '.join(words + ([mark] if mark else []))
        if index % 3 == 1:
            text = plain_words(text)
        with Image.new('L', (width, 75)) as mask:
            ink = ImageDraw.Draw(mask)
            value = visual(text)
            ink.text((x, 4), value, font=fonts[size], fill=255, anchor='rt')
            a, b, c, d = mask.getbbox()
            with mask.crop((a, b, c, d)) as glyphs:
                darkness = rng.randint(25, 90)
                page.paste(darkness, (a, y+b, c, y+d), glyphs)
            truth.append((text, (a/width, (y+b)/height, c/width, (y+d)/height)))

    line(585, 70, 23, 3)
    line(690, 141, 35, 4)
    for row in range(8):
        y = 224 + 56 * row
        if index % 3 != 1:
            line(870, y, 30, 3 + row % 2)
            line(438, y + (index % 5 - 2), 30, 3 + (row+1) % 2)
        else:
            line(855, y, 30, 7 + row % 3)
    for row in range(5):
        line(846, 720 + 38 * row, 23, 8 + row % 3)
    draw.line((645, 925, 860, 925), fill=90, width=2)
    for row in range(4):
        line(856, 944 + 34 * row, 19, 8 + row % 2, str(row + 1))
    for _ in range(46):
        x, y = rng.randrange(width), rng.randrange(height)
        draw.ellipse((x, y, x+1, y+1), fill=rng.randint(90, 205))
    draw.ellipse((14, 580, 53, 641), fill=144)
    with page.filter(ImageFilter.GaussianBlur(.35 + (index % 4) * .13)) as damaged:
        damaged.save(path, quality=84 - index % 3 * 7)
    return truth


def plain_words(text):
    return ''.join(char for char in text if not combining(char))


def observed(job, truth, overlay=None):
    reader = reading.Heocr()
    cancel = Event()
    doc, _, _ = reader._read_document(job, cancel)
    sizes = {p.index: (p.width, p.height) for p in doc.pages}
    before = []
    for block in doc.blocks:
        w, h = sizes[block.page or 0]
        for line in block.lines or ():
            a, b, c, d = line.bbox
            before.append(Line([Word(t) for t in line.text.split()], box=(a/w, b/h, c/w, d/h)))
    after = [Line(list(line.words), box=line.box) for line in before]

    with Image.open(job.scan) as scan, reader._line_reader(doc, cancel) as recognize:
        recover(scan, after, recognize, cancel)
        if overlay is not None:
            with scan.convert('RGB') as sheet:
                draw = ImageDraw.Draw(sheet)
                for line in after:
                    if line.box:
                        a,b,c,d = line.box
                        mark = '#006bbb' if line in before else ('#138126' if line.words else '#c12020')
                        draw.rectangle((a*sheet.width,b*sheet.height,c*sheet.width,d*sheet.height),
                                       outline=mark, width=2)
                sheet.save(overlay)
    if truth is None:
        return len(before), sum(bool(line.words) for line in after), sum(not line.words for line in after)

    def covers(box, expected):
        x0, y0, x1, y1 = expected
        return (min(x1, box[2]) - max(x0, box[0]) >= .62 * (x1 - x0)
                and min(y1, box[3]) - max(y0, box[1]) >= .48 * (y1 - y0))

    def count(lines, require_text):
        return sum(any(line.box and covers(line.box, box) and
                       (not require_text or line.words and
                        SequenceMatcher(None, plain(text), plain(line.text)).ratio() >= .52)
                       for line in lines) for text, box in truth)

    return len(truth), count(before, True), count(after, True), count(after, False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--font', required=True)
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--trial-images', nargs='*', type=Path, default=[])
    args = parser.parse_args()
    net.install()
    with TemporaryDirectory(dir=args.scratch) as tmp:
        root = Path(tmp)
        jobs = []
        for index in range(60):
            scan = root / f'{index}.jpg'
            truth = made_page(scan, index, args.font)
            jobs.append((PageJob(str(index), scan, 'old' if index % 3 == 1 else 'pointed'), truth))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda args: observed(*args), jobs))
        print('invented (truth, first pass, read after, ink covered after):',
              [sum(col) for col in zip(*results)], flush=True)

        made = Path(__file__).resolve().parents[1] / 'madeup'
        truth = json.loads((made / 'truth.json').read_text(encoding='utf-8'))
        store = intake.create_book([made / 'scans'], root)
        results = []
        for page in store.book().pages:
            rows = [(' '.join(w['text'] for w in line['words']), line['box']) for line in truth[page]]
            results.append(observed(PageJob(page, intake.prepare_scan(store, page), 'pointed'), rows))
        print('made-up book:', [sum(col) for col in zip(*results)], flush=True)
        for path in args.trial_images:
            overlay = args.scratch / f'{path.stem}-overlay.png'
            print(path.name, observed(PageJob(path.stem, path, 'pointed'), None, overlay), flush=True)


if __name__ == '__main__':
    main()
