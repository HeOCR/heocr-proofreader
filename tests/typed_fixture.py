"""An invented typed Word file of the made-up book (tests/madeup), for review-mode tests.

Right to left, with a word typed across two runs, a pointed poem in a table, a footnote, Word 2010 attributes that only
``mc:Ignorable`` makes legal, and five slips for the reviewer: a wrong letter, a word too many, a word left out, a wrong letter
in the footnote and in a pointed word."""

import io
import zipfile

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
      'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" mc:Ignorable="w14"')
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'


def run(text, bold=False):
    style = "<w:b/><w:bCs/>" if bold else ""
    return f'<w:r><w:rPr>{style}<w:rtl/></w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def para(n, *runs, style=""):
    kind = f'<w:pStyle w:val="{style}"/>' if style else ""
    return f'<w:p w14:paraId="0000000{n}" w14:textId="77777777"><w:pPr>{kind}<w:bidi/><w:jc w:val="both"/></w:pPr>{"".join(runs)}</w:p>'


POEM = [("הַיָּם הוּא דֶּלֶת בְּלִי מַנְעוּר", "וְהָרוּחַ יָד קְטַנָּה"), ("אֲנִי הוֹלֵךְ וְלֹא אֶשְׁאַל", "אִם יֵשׁ בַּדֶּרֶךְ לְבָנָה"),
        ("הַחוֹף נִשְׁאַר כְּמוֹ מִכְתָּב", "שֶׁלֹּא נִקְרָא עַד סוֹפוֹ"), ("וּבַמַּגְדָּל עוֹד אוֹר זָהָב", "שׁוֹמֵר לִי עַל מְקוֹמוֹ")]


def typed_file() -> bytes:
    cells = "".join("<w:tr>" + "".join(f'<w:tc><w:tcPr><w:tcW w:w="4000" w:type="dxa"/></w:tcPr>{para(9, run(line))}</w:tc>'
                                       for line in row) + "</w:tr>" for row in POEM)
    body = "".join([
        para(1, run("פרק ראשון: הספינה"), style="Heading1"),
        para(2, run("בבוקר יום החמישי נכנסה אל הנמל ספי"), run("נח", bold=True),
             run(" קטנה, ודגל ירוק בראש תרנה. איש לא הכיר מאוד את הדגל, וגם הזקנים שבין הדייגים משכו בכתפם.")),
        para(3, run("שומר המגדלור ירד במדרגות, והפנס דולק בידו. ״מאין באתם?״ קרא, אבל הרוח לקחה את קולו והשיבה אותו אל הסלעים.")),
        para(4, run("רק הנערה שישבה על החבית ידעה לקרוא את האותיות שעל הדופן. היא קראה אותן פעמיים, ולא אמרה לאיש דבר.")),
        para(5, run("בערב התאספו כולם במחסן החבלים. הדליקו שלוש עששיות, והקפיטן סיפר על אי שאין לו שם"),
             '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>',
             run(", ועל עצים שפריים טעמו כטעם המלח.")),
        para(6, run("״אנו מבקשים רק מים וקמח״, אמר, ״ובהגיע השחר נפליג.״")),
        para(7, run("הדייגים הביטו זה בזה, והגדןל שבהם קם ראשון. כך התחיל המסחר, ובסופו נשארו על השולחן חמש קונכיות ומפה אחת.")),
        para(8, run("שִׁיר הַמַּ"), run("לָּח", bold=True), style="Heading2"),
        f'<w:tbl><w:tblPr><w:bidiVisual/><w:tblW w:w="0" w:type="auto"/></w:tblPr><w:tblGrid><w:gridCol w:w="4000"/>'
        f'<w:gridCol w:w="4000"/></w:tblGrid>{cells}</w:tbl>',
    ])
    notes = ('<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
             '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
             '<w:footnote w:id="1">' + para(10, '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>',
                                            run(" במפות הישנוח הוא נקרא בפשטות ״האי״.")) + '</w:footnote>')
    files = {
        "[Content_Types].xml": XML + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>'
        '</Types>',
        "_rels/.rels": XML + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/_rels/document.xml.rels": XML + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/></Relationships>',
        "word/document.xml": XML + f'<w:document {NS}><w:body>{body}<w:sectPr><w:footnotePr><w:numFmt w:val="hebrew1"/></w:footnotePr>'
        '<w:pgSz w:w="11906" w:h="16838"/><w:bidi/></w:sectPr></w:body></w:document>',
        "word/footnotes.xml": XML + f'<w:footnotes {NS}>{notes}</w:footnotes>',
        "word/styles.xml": XML + f'<w:styles {NS}><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
        '<w:rPr><w:sz w:val="32"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style></w:styles>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def parts_of(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}
