# Word export

Export writes the current text of all read pages, including pages the proofreader is still working on. The report identifies unfinished pages and strong review marks. An unread page has no words to export.

Word uses the same text and reading order as the draft, including running heads, printed folios at their shown positions, hyphens and notes. Prose rows can share a paragraph. A printed folio inside a continued paragraph keeps its own line. Empty review places have no draft words and do not generate text.

Each printed verse row has a line break within its stanza. A detached stanza label keeps its line. A tab separates the measured halves of a printed row. A stanza starts a new paragraph. A short centered speaker label stays on its printed row, with any stage direction beside it and a line break before the speech. Inline speaker cues have a separate run.

A printed note becomes a Word footnote when its mark at the foot and its unique body reference agree. Both marks keep their displayed text. Any unpaired or ambiguous note rows stay in the document where they appeared in the draft. The Word note has a bookmark at its original place in the reading order, including when a printed folio follows it. The proofreader's own annotations are Word comments.

A full prose line can continue onto the next page when the opening is flush and the last line is unfinished. A colon, dialogue dash, heading, verse or list starts a new paragraph. After a sentence ends, a full line continues only when the other paragraphs show that this book indents its openings and the next line is flush. The checkbox on the first body line shows the decision. Changing it saves an explicit join or break.

The screen-to-Word test checks each word of the invented book in order, including footnotes, and checks both individual-page and complete-book exports. Set `HEOCR_EXPORT_SAMPLES` to one or more local library directories separated by the platform's path separator to run the same check on external samples. Each listed book must have drafts or saved readings on every page in that library. Sample scans and transcriptions stay off the repository.

## Typed marks and the text export

`**bold**`, `^{12}` and `[^1]` with a `[^1]: note` line (`heocr_proofreader.marks`) are kept in the saved text. The Word export turns them into real bold, real superscript and real footnotes. The printed marker is kept as typed (per page, not renumbered): a footnote marker uses Word's custom mark, so a book whose notes are not 1..n keeps its own signs. A mark with no partner (an odd number of `**` on a page, a `[^9]` with no note line) stays plain text. The text export (`export_text`) writes a UTF-8 `.txt` of the book without running heads and page numbers; the marks are kept by default, or stripped with `strip_marks`.

## The proofreading-ready preset

The Word and text exports of the app default to the **proofreading-ready** preset (`heocr_proofreader.export._ready`). The checkbox "Keep the printed lines and layout" in the export dialog gives the older layout export instead; the library functions `export_docx` and `export_text` still default to the layout, and take `preset="proofreading-ready"`.

- Hard paragraph breaks only. The prose lines of one paragraph become one paragraph, with no soft line breaks. In a poem every line is a paragraph of its own. A paragraph that goes on over a page boundary is not joined: the page marker closes the page.
- The printed page number is a separate marker paragraph, `[עמ׳ 17]`, at the end of its page, never inside the page text. The page's lines are in the draft's reading order, so a two-column page flows on from its first column into the next. Running heads are left out.
- A word split at the end of a line by a hyphen or a maqaf is joined when the two halves make a word of the lexicon (`deciding/hebrew_words.txt.gz`, with prefixes). A maqaf whose halves are both words and whose join is not a word (a real compound such as על־ידי) keeps its maqaf, with no space. A hyphen that makes no word stays as printed.
- No space before `? ! : ; . , )` and none after `(`.
- Letter-spaced emphasis (four or more single letters separated by spaces, such as מ ו ד ג ש) becomes one word marked bold (`**מודגש**`), real bold in Word. Shorter runs are left alone.
- Proofreader notes (Word comments) and the printed layout (verse halves, tabs) are not part of this preset.

## Importing an existing transcription

Menu → "Import an existing transcription" lays a typed version of the book (.docx or .txt) over the pages heocr has read.
The transcription is the default for every word. Only where its letters differ from the OCR is a place marked ("strong"),
with the transcription's word first and the OCR's second; the word's crop from the scan is shown as for any marked word,
and Next steps through the suspects only. Differences in niqqud, punctuation and full or defective spelling are not
suspects. Words the proofreader already settled are never touched. The export is the proofreading-ready export.

The file is cut into pages by the words that match each page's OCR; in a Word file, words highlighted light blue are read as
the first words of each page and cut the book exactly when their count fits the pages. `&&&` (start of a work) and
`[a title added by the typist]` are editing marks and are dropped. The optional integrity check marks quotation marks and
brackets that were opened and not closed (soft). Code: `imported.py`.
