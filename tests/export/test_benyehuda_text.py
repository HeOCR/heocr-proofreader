"""The Ben-Yehuda text file holds what the Word file holds, in plain text."""

from heocr_proofreader.export import _benyehuda as by


def test_paragraphs_verse_headings_and_notes_in_plain_text():
    ref = f"{by.REF_OPEN}1{by.REF_CLOSE}"
    blocks = [
        by.Blk("heading", "כותרת"),
        by.Blk("text", f"פסקה ראשונה{ref}."),
        by.Blk("verse", "{1} שורה א"),
        by.Blk("verse", "{2} שורה ב", last=True),
        by.Blk("verse", "{3} בית שני", last=True),
        by.Blk("text", "פסקה שנייה."),
    ]
    text = by.text_of(blocks, ["הערה אחת"])
    assert text == ("כותרת\n\nפסקה ראשונה[1].\n\n{1} שורה א\n{2} שורה ב\n\n{3} בית שני\n\nפסקה שנייה.\n\n[1] הערה אחת\n")
