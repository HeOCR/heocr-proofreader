#!/usr/bin/env python3
"""The made-up book of the tests: ``tests/madeup``. Run by hand when it has to change; needs Chrome and Pillow.

Every sentence is invented, nothing is copied from a book. Two scans: ``1.png``, a spread (pages 5 and 6: a heading, prose, a footnote), and
``2.png``, a poem with niqqud (page 7). The text has an old spelling and a printing error on purpose: readers must leave both.

    truth.json           page id -> the lines as printed, with the words' places (model.PageText's shape, without choices)
    readings/<reader>/   the readers' answers, made from the truth with planted mistakes (model.Reading); claude refuses a page
    pasted-book.txt      the whole book as someone copies it out of Gemini: paragraphs joined, page numbers in place, no page breaks
"""
import json, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "src"))
from heocr_proofreader.model import Line, Reading, Word, dump, reading_from_text
OUT = ROOT / "tests" / "madeup"; CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; DPI = 200
# kind | text. "|" inside verse and prose is the paragraph's end.
PAGES = {
    "p0001r": [("running_head", "סיפורי הנמל"), ("heading", "פרק ראשון: הספינה"),
               ("text", "בבוקר יום החמישי נכנסה אל הנמל ספינה קטנה, ודגל ירוק בראש תרנה. איש לא הכיר את הדגל, וגם הזקנים שבין הדייגים משכו בכתפם."),
               ("text", "שומר המגדלור ירד במדרגות, והפנס עוד דולק בידו. ״מאין באתם?״ קרא, אבל הרוח לקחה את קולו והשיבה אותו אל הסלעים."),
               ("text", "רק הנערה שישבה על החבית ידעה לקרוא את האותיות שעל הדופן. היא קראה אותן פעמיים, ולא אמרה לאיש דבר."), ("page_number", "5")],
    "p0001l": [("running_head", "הספינה"),
               ("text", "בערב התאספו כולם במחסן החבלים. הדליקו שלוש עששיות, והקפיטן סיפר על אי שאין לו שם*, ועל עצים שפריים טעמו כטעם המלח."),
               ("text", "״אנו מבקשים רק מים וקמח״, אמר, ״ובהגיע השחר נפליג.״ הדייגים הביטו זה בזה, והגדןל שבהם קם ראשון."),
               ("text", "כך התחיל המסחר, ובסופו נשארו על השולחן חמש קונכיות ומפה אחת."), ("footnote", "* במפות הישנות הוא נקרא בפשטות ״האי״."), ("page_number", "6")],
    "p0002": [("running_head", "סיפורי הנמל"), ("heading", "שִׁיר הַמַּלָּח"),
              ("verse", "הַיָּם הוּא דֶּלֶת בְּלִי מַנְעוּל|וְהָרוּחַ יָד קְטַנָּה|אֲנִי הוֹלֵךְ וְלֹא אֶשְׁאַל|אִם יֵשׁ בַּדֶּרֶךְ לְבָנָה"),
              ("verse", "הַחוֹף נִשְׁאַר כְּמוֹ מִכְתָּב|שֶׁלֹּא נִקְרָא עַד סוֹפוֹ|וּבַמַּגְדָּל עוֹד אוֹר זָהָב|שׁוֹמֵר לִי עַל מְקוֹמוֹ"), ("page_number", "7")],
}
CSS = "@page{margin:0}body{margin:0;direction:rtl;background:#f6f1e4;color:#1d1a16;font:15pt/1.5 'Frank Ruhl Libre'}.s{display:flex}.p{box-sizing:border-box;width:148mm;height:210mm;padding:16mm 17mm;position:relative}" \
      ".running_head{text-align:center;font-size:11pt;margin-bottom:7mm}.heading{text-align:center;font-size:20pt;font-weight:700;margin:4mm 0 7mm}.text{text-align:justify;text-indent:6mm}.verse{margin:0 22mm 7mm}.verse b{display:block;font-weight:400}" \
      ".footnote{position:absolute;bottom:24mm;right:17mm;left:17mm;font-size:11pt;border-top:1px solid #555;padding-top:2mm}.page_number{position:absolute;bottom:12mm;right:0;left:0;text-align:center;font-size:12pt}"
JS = "addEventListener('load',async()=>{await document.fonts.ready;const o=[];document.querySelectorAll('i').forEach(e=>{const r=e.getBoundingClientRect();o.push([e.dataset.p,+e.dataset.b,+e.dataset.l,e.textContent,r.left,r.top,r.right,r.bottom])});document.getElementById('o').textContent=JSON.stringify(o)})"


def html(pages):
    out = []
    for p in pages:
        body = []
        for b, (kind, text) in enumerate(PAGES[p]):
            rows = text.split("|")
            spans = [" ".join(f"<i style='font-style:normal' data-p={p} data-b={b} data-l={n}>{w}</i>" for w in row.split()) for n, row in enumerate(rows)]
            body.append(f"<div class={kind}>" + ("".join(f"<b>{s}</b>" for s in spans) if kind == "verse" else " ".join(spans)) + "</div>")
        out.append(f"<div class=p>{''.join(body)}</div>")
    return f"<!doctype html><meta charset=utf-8><style>{CSS}</style><div class=s>{''.join(out)}</div><pre id=o hidden></pre><script>{JS}</script>"


def chrome(page, w, h, *what):
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "a.html"; f.write_text(page, "utf-8")
        return subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={t}/c", f"--window-size={w},{h}", f"--force-device-scale-factor={DPI / 96}",
                               "--virtual-time-budget=4000", *what, f.as_uri()], capture_output=True, text=True, timeout=180).stdout


def main():
    from PIL import Image
    truth = {}
    for name, pages in (("1", ["p0001r", "p0001l"]), ("2", ["p0002"])):
        w, h = round(148 / 25.4 * 96) * len(pages), round(210 / 25.4 * 96); page = html(pages)
        png = OUT / "scans" / f"{name}.png"; chrome(page, w, h, f"--screenshot={png}")
        with Image.open(png) as im: im.convert("L").quantize(16).save(png, optimize=True)
        found = json.loads(re.search(r'<pre id="o"[^>]*>(.*?)</pre>', chrome(page, w, h, "--dump-dom"), re.S)[1])
        each = w / len(pages)
        for at, p in enumerate(pages):
            left = w - each * (at + 1); lines = []; last = None
            for _, b, row, text, x0, y0, x1, y1 in (f for f in found if f[0] == p):
                box = ((x0 - left) / each, y0 / h, (x1 - left) / each, y1 / h)
                if last is None or last[0] != b or last[1] != row or abs(y0 - last[2]) > 6: lines.append(Line([], PAGES[p][b][0], None, b, "*" if PAGES[p][b][0] == "footnote" else None))
                lines[-1].words.append(Word(text, box, True)); last = (b, row, y0)
            for l in lines: l.box = (min(x.box[0] for x in l.words), min(x.box[1] for x in l.words), max(x.box[2] for x in l.words), max(x.box[3] for x in l.words))
            truth[p] = lines
    (OUT / "truth.json").write_text(json.dumps({p: dump(l) for p, l in truth.items()}, ensure_ascii=False, indent=1), "utf-8")
    bare = lambda s: re.sub("[֑-ֽֿ-ׇ]", "", s)
    def spoiled(lines, changes, places=True, points=True):
        out = []
        for l in lines:
            words = []
            for w in l.words:
                t = changes.get(w.text, w.text)
                if t: words.append(Word(t if points else bare(t), w.box if places else None, places))
            if words: out.append(Line(words, l.kind if places else "text", l.box if places else None, l.paragraph, None))
        return out
    def save(reader, page, reading):
        f = OUT / "readings" / reader / f"{page}.json"; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(dump(reading), ensure_ascii=False, indent=1), "utf-8")
    # what each reader gets wrong: heocr small letters, gemini "corrects" the print and leaves a word out, the new reader almost nothing
    H = {"תרנה.": "חרנה.", "הדופן.": "הדופו.", "הקפיטן": "הקפיטו", "וקמח״,": "וקמה״,", "דֶּלֶת": "דָּלֶת", "מִכְתָּב": "מכתב"}
    N = {"הסלעים.": "הסלעיס.", "קְטַנָּה": "קְטַנָה"}
    G = {"והגדןל": "והגדול", "בכתפם.": "בכתפיהם.", "רק": "", "סוֹפוֹ": "סוֹפוּ"}
    C = {"עששיות,": "עששיות", "וקמח״,": "וקמח״,"}
    for p, lines in truth.items():
        save("heocr", p, Reading("heocr", "heocr", lines=spoiled(lines, H), version="made-up", raw=""))
        save("heocr-n2", p, Reading("heocr-n2", "heocr", lines=spoiled(lines, N), version="made-up", raw=""))
        text = "\n".join(" ".join(w.text for w in l.words) for l in spoiled(lines, G, places=False)); save("gemini", p, reading_from_text(text, "gemini", "gemini", version="made-up", cost_usd=0.01))
        text = "\n".join(" ".join(w.text for w in l.words) for l in spoiled(lines, C, places=False))
        save("claude", p, Reading("claude", "claude", "refused", "safety", version="made-up") if p == "p0001l" else reading_from_text(text, "claude", "claude", version="made-up", cost_usd=0.02))
    book = []
    for p, blocks in PAGES.items():
        for kind, text in blocks: book.append("\n".join(" ".join(G.get(w, w) for w in row.split()).replace("  ", " ").strip() for row in text.split("|")))
    (OUT / "pasted-book.txt").write_text("\n\n".join(book) + "\n", "utf-8")


if __name__ == "__main__": main()
