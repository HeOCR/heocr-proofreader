# Word export

Export writes the current text of all read pages, including pages the proofreader is still working on. The report identifies unfinished pages and strong review marks. An unread page has no words to export.

Word uses the same text and reading order as the draft, including running heads, printed folios at their shown positions, hyphens and notes. Prose rows can share a paragraph. A printed folio inside a continued paragraph keeps its own line. Empty review places have no draft words and do not generate text.

In the layout and Ben-Yehuda Word exports, a clear gap in otherwise evenly spaced verse can start a stanza. A join the proofreader chose takes priority. This works on measured verse rows and leaves unmeasured text alone.

These two exports also check word boxes on the scan. Several unusually thick stems against ordinary type on the page, or wide regular gaps between at least four letters, give bold. Three stems leaning together can give italics in either script. The effects end at that word. Small, mixed or ambiguous samples may stay plain. The export leaves typed marks in charge and skips inferred styling where the library's text rules change the word sequence. This does not edit the project or change a corrected copy of an existing Word file.

Each printed verse row has a line break within its stanza. A detached stanza label keeps its line. A tab separates the measured halves of a printed row. When the boxes of the words touch, although the print has a gap between the halves, the rows of the poem tell together where it is: most of them have two words that are too wide for their letters at the same place. The halves are about as long as each other, so the place is near the middle. In other poems the left half begins where the right one ends; there the gap is as wide in nearly every row and much wider than the others of its row. The reader measures the white of most such poems on the scan (docs/reading.md), and then the words leave the gap free. A stanza starts a new paragraph. A short centered speaker label stays on its printed row, with any stage direction beside it and a line break before the speech. Inline speaker cues have a separate run.

A printed note becomes a Word footnote when its mark at the foot and its unique body reference agree. Both marks keep their displayed text. Any unpaired or ambiguous note rows stay in the document where they appeared in the draft. The Word note has a bookmark at its original place in the reading order, including when a printed folio follows it. The proofreader's own annotations are Word comments.

All three kinds of Word file find the notes of the whole book in the same way (`export/_notes.py`):

- A mark in the text is a raised number (`⁴`), a number with a bracket or right behind a word, letters that the proofreader raised, `^{4}` or a typed `[^4]`. † and ‡ are marks too, and so is a letter with a bracket (`א)`) that stands alone, that the proofreader raised, or that is stuck to a word which is no word with it. A mark can stand in a heading or a caption; the same mark in the text goes first. It can lead to a printed note as well as to a typed `[^4]:` one. Two notes with one mark, or two places for a printed one, are not linked: nothing is guessed.
- A note without a full stop at the foot of a page goes on in the rows that open the foot of the next page, when these have no mark and the next note there has the next number, or no mark on that page lacks its note.
- A paragraph without a mark under a note is that note's next paragraph, when no mark on the page lacks its note.
- Between notes 4 and 6, a paragraph without a mark is note 5, when the text has one 4, one 5 and one 6 in that order.

These rules, and the ones for lists, chapter summaries and the halves of a poem below, come from HeOCR_Join, a script that a volunteer proofreader (GitHub: ehud-s) wrote and shared in [issue 291](https://github.com/HeOCR/heocr-proofreader/issues/291). The code here is new.

Two things are paragraphs in every kind of file although the readers do not show them as such (`export/_structure.py`). Rows that open with א. and ב., or (1) and (2), at the same distance from the edge and with only prose between them, each start a paragraph, also over a page break; one such row alone does not. Two or more centred rows of one width under a chapter's title, with white under them, are one paragraph. What the proofreader said about a paragraph goes before both.

One function decides whether the first paragraph of a page goes on from the page before (`page_breaks` in `export/_paragraphs.py`). The checkbox on the first body line shows its answer, and the Word and text files follow it; what the proofreader ticked or unticked goes first. A full prose line goes on when the opening is flush and the last line is unfinished. A short last line, an indented opening, a colon, a dialogue dash, a heading, a poem or an item of a list ("3.", "ג)") starts a new paragraph. After a sentence ends, a full line goes on only when the other paragraphs show that this book indents its openings and the next line is flush. A word that the page cuts at a hyphen always goes on. Where a page has no other line to measure, a sentence that has not ended goes on. Captions and empty pages in between do not count. Two exceptions: the printed layout keeps the printed order, so a caption or an empty page between the halves parts them there, and the proofreading-ready form ends every page with its page marker. In the Ben-Yehuda form a short line beside a picture, which may be its caption, is joined only when the proofreader says so. A stanza goes on without a space only when the box is ticked. Changing the box saves an explicit join or break.

The screen-to-Word test checks each word of the invented book in order, including footnotes, and checks both individual-page and complete-book exports. Set `HEOCR_EXPORT_SAMPLES` to one or more local library directories separated by the platform's path separator to run the same check on external samples. Each listed book must have drafts or saved readings on every page in that library. Sample scans and transcriptions stay off the repository.

## Typed marks and the text export

`**bold**`, `^{12}` and `[^1]` with a `[^1]: note` line (`heocr_proofreader.marks`) are kept in the saved text. The Word export turns them into real bold, real superscript and real footnotes. The printed marker is kept as typed (per page, not renumbered): a footnote marker uses Word's custom mark, so a book whose notes are not 1..n keeps its own signs, and the mark stands at the head of the note too. A mark with no partner (an odd number of `**` on a page, a `[^9]` with no note line) stays plain text. So do the stars of printed notes, as in `הסירה** יצאה` or `** שם.`: no bold opens at the end of a word or before a space. Bold elsewhere on that page stays bold. Bold that is still open at the end of a page and ends on the next one is bold on both; running heads, page numbers and notes between them are not. The text export (`export_text`) writes a UTF-8 `.txt` of the book without running heads and page numbers; the marks are kept by default, and letters that the proofreader raised are written `^{2}`. Without marks (`marks.plain`) the words stay, and so does a mark with no partner, which is text.

## The proofreading-ready preset

The Word and text exports of the app default to the **proofreading-ready** preset (`heocr_proofreader.export._ready`). The checkbox "Keep the printed lines and layout" in the export dialog gives the older layout export instead; the library functions `export_docx` and `export_text` still default to the layout, and take `preset="proofreading-ready"`.

- Hard paragraph breaks only. The prose lines of one paragraph become one paragraph, with no soft line breaks. In a poem every line is a paragraph of its own. A paragraph that goes on over a page boundary is not joined: the page marker closes the page.
- The printed page number is a separate marker paragraph, `[עמ׳ 17]`, at the end of its page, never inside the page text. The page's lines are in the draft's reading order, so a two-column page flows on from its first column into the next. Running heads are left out.
- A word split at the end of a line by a hyphen or a maqaf is joined when the two halves make a word of the lexicon (`deciding/hebrew_words.txt.gz`, with prefixes). A maqaf whose halves are both words and whose join is not a word (a real compound such as על־ידי) keeps its maqaf, with no space. A hyphen between Hebrew letters is written as a maqaf, and a long dash (—) as the dash `–`.
- No space before `? ! : ; . , )` and none after `(`.
- Letter-spaced emphasis (four or more single letters separated by spaces, such as מ ו ד ג ש) becomes one word marked bold (`**מודגש**`), real bold in Word. Inside bold that the proofreader typed it is bold already. Shorter runs are left alone.
- Stanzas are set apart: by space under the last line of a stanza in Word, by a second empty line in the text file. The rows of one caption are one paragraph.
- In the Word file a printed note that has its place in the text is a Word footnote with its printed mark. In the text file the notes stay where they were read.
- Proofreader notes (Word comments) and the printed layout (verse halves, tabs) are not part of this preset. Only the Word file with the printed layout has the notes; for every other file the export window says how many are left out. The same message says how many printed notes stay in the text because no single place was found for them, and on which pages; each page number opens its page.

## Importing an existing transcription

Menu → "Import an existing transcription" lays a typed version of the book (.docx or .txt) over the pages heocr has read.
The transcription is the default for every word. Only where its letters differ from the OCR is a place marked ("strong"),
with the transcription's word first and the OCR's second; the word's crop from the scan is shown as for any marked word,
and Next steps through the suspects only; the editor calls the two sides "typed" and "print". A difference only in niqqud
or punctuation is not a suspect (a ו or י more or less is a difference in letters): by Settings → "Reviewing a typed file" it gets a soft mark, to look
at after the others (default), a strong mark like any difference, or none. A change of that setting marks the open book again.
What the readers often get wrong is no difference: a run of dots read unevenly, a slash not read, two Hebrew words read as one.
Around a slash the printed spaces count, where both readers see the same: none on either side ("this/that") takes none, a printed one stays,
and a single one (between verses) may be balanced by another.
Words the proofreader already settled are never touched. The export is the proofreading-ready export.

A Word file is cut into pages at its page breaks, or without any at the words highlighted light blue (the first words of each
page), or without these by the words that match each page's OCR; the window says which, and shows it when the numbers of pages
and images differ ("Which text is on which image" in `docs/review-mode.md`). `&&&` (start of a work) and
`[a title added by the typist]` are editing marks and are dropped. The optional integrity check marks quotation marks and
brackets that were opened and not closed (soft). Code: `imported.py`.

### The typed Word file, corrected

A Word file laid over the book is kept in the book (`transcription/typed.docx`) with, for each page, where each of its words is
in the file. Its footnotes are read too, and each goes after the part of the page that refers to it, where the print has it.
The export dialog then offers "The typed file, corrected": the same file with the proofreader's decisions in it, and beside it
a list of the changes (page, line, typed, after proofreading, decided by).

- Nothing but the changed letters is written. The XML is changed as text, not rebuilt, so styles, tables, right-to-left and
  bidi runs, footnotes, comments and namespaces stay byte for byte; a new letter goes into the run of the letter it replaces
  or follows. Code: `typed_word.py`, `export/_changes.py`.
- Settings → "Reviewing a typed file": the corrected file is the typed file itself (default) or a new Ben-Yehuda file; the
  list of changes is Word (default), CSV (UTF-8 with a byte-order mark, for Excel) or text.
- It is saved like the other files: every button works meanwhile, the dialog shows how far it is, and **Cancel saving** leaves both
  older files as they were (`docs/window.md`).
- The save dialog asks only about the typed file. A list with that name that is already there, and that this window did not
  write or that someone changed since, is kept: the new one gets a number ("book - changes 2.docx").

## Export to Word in Ben-Yehuda format

The export dialog (and the book menu) has a button "Export to Word in Ben-Yehuda format" (ייצוא לוורד בפורמט פב"י). It writes a Word file that
follows the Project Ben-Yehuda digitisation rules (`preset="ben-yehuda"`, code in `export/_benyehuda.py`). The rules and the way the
Word file is built are adapted, with credit, from **scan2word** by Boris Segal (MIT licence, see `NOTICE-scan2word.md`); the part of
his tool that talks to Gemini is not used: the input is heocr's reading as the proofreader corrected it.

- Paragraphs by the source, joined over a page break when the box on the page's first line says so (above). Running heads and page
  numbers are left out.
- Real Word footnotes, anchored where the page refers to them (a printed note at the foot is paired with its one reference in the
  text; the proofreader's typed `[^1]` notes work the same), and numbered by Word. The bracket of a mark, as in `¹)`, goes with it. A note that cannot be paired stays in the text, after the paragraph that goes on over the page.
- Poetry: every line is a paragraph, stanzas are set apart; a printed line number typed as `{5} text` stays as the number in the
  margin with a hanging indent.
- A word split at the end of a line is joined when the whole is in the lexicon, also when each half could be a word ("הרא־שונה"). The
  first half keeps its maqaf when it ends in a final letter, or is one of the short words that take one (על, אי, בין;
  `_BEFORE_MAQAF` in `export/_ready.py`). The proofreading-ready export joins only when a half is no word.
  When nothing tells whether the line cut one word or two, the maqaf stays. The export window lists such a word with its page, and also one that
  was joined because the book has it elsewhere but the lexicon does not; a click opens the place (`doubtful_split`). A word that the proofreader typed is not listed.
- One kind of quotation marks (`"` and `'`), gershayim, maqaf (`־` inside a word) and dash (`–` with a space each side, none between
  numbers); no space before `, . ; : ! ?`; Hebrew letter ligatures and doubled niqqud marks are normalised.
- `**bold**` is bold, also over more than one paragraph or line of verse, and over the end of a page, `^{12}` and the letters that the proofreader raised are superscript, `<r>text</r>` is Rashi script (the font Noto Rashi Hebrew must be installed in Word).
- Light words printed on a dark box, as at the opening of a magazine column, are bold (`boxed.py` finds the boxes on the scan). Where the
  proofreader typed bold marks in the line, those count instead.
- A foreign letter that stands for a Hebrew one inside a Hebrew word (`שלوם`) becomes Hebrew only in a word that nobody settled. A word that the
  proofreader typed, chose or confirmed keeps its letters, and so does one whose foreign letters two readers have (`ויטמיןB`).
- Letter-spaced emphasis (four or more single letters with a space between, such as מ ו ד ג ש) is one bold word (`**מודגש**`): the
  Ben-Yehuda way to give printed letter-spacing. Shorter runs are left alone.
- A picture, or the mark at its place, and its caption are one unit: two empty lines before it and two after it, and none between them.
- Word centres the caption like the picture or mark and keeps them together across a page break. A short line just under the
  picture that might be a caption can share its spacing while staying ordinary text. A caption has a green background. Latin text is a left-to-right run inside the right-to-left paragraph.
- Right to left everywhere; font Narkisim 12 pt; headings use Word's Heading 1.

- Pictures: the reader gives lines of text only, so a picture is found on the scan as a large connected area of ink that no text
  line covers (a photograph, a drawing, a map; `export/_figures.py`). As section 10 of the typing guidelines asks, a mark stands at its
  place among the paragraphs (by height on the page), red in the Word file: `תמונה 12 קובץ 4` is a picture on page 12 of the book, in
  the fourth scan (`PICTURE_MARK` in `export/_benyehuda.py`). The page is the number printed there, or the one that fits the numbers
  before and after it; `?` when they do not say. Its caption is typed under it, green in the Word file. In the export window the
  person can choose the pictures themselves instead, cut from the scan (Word only), or no mark, for pictures that may not be published;
  the captions stay. The app remembers the choice. A caption is a line the proofreader marked as one, or a short centred line just under
  or over the picture; a line of a marked caption goes before the other column's text that stands nearer. A heuristic: dense areas, the
  dark areas that the reader kept out of the text (a pale photograph), and a drawing whose lines are one mark that goes through its whole
  inside. A drawing in several faint pieces may be missed, and a page of text the reader missed is not taken for a picture (it has gaps
  between its rows). A row of one or two words inside a picture is its label and is left out, but not a row of a paragraph with longer
  rows and not a title in large type.
- Embedded pictures keep their share of the printed column, measured from prose above and below them.
  With fewer than two usable rows the usual pixel size and page limits apply. The aspect ratio and height limit always apply.
- For embedded pictures only, the library Word export straightens the copy when all four outer edges are clear and agree on
  a tilt between 0.3° and 5°. It samples the original crop once, leaving a narrow strip of the actual paper around the edges.
  A short gap is allowed when the surviving portions of the edge agree, with support near both ends.
  An unclear frame, a drawing outside it or too little margin leaves the usual crop in place. The scan is unchanged.
  Pass `straighten_pictures=False` to `export_docx` to turn this off. This does not affect placeholders or tables.
- A complete rectangular rule around ordinary lines can become a single Word cell with editable text. Line ends inside the
  rule determine centre, right or justified alignment. Centred frames keep each printed line separate,
  including lines read as verse. The reader stores line boxes and no frame, so the export checks the
  scan. It skips ambiguous alignment, overlapping pictures, partial rules and grids. A row that was read from the frame's own rule is
  left out when the scan shows nothing else there; when letters touch the rule there is no frame and all the text stays. Use `frame_text=False` in
  `export_docx` to disable this for library Word files.
- The proofreader can mark pictures on the scan (the button above it; `window/ui/pictures.js`): draw a box, move it, size it, take it away,
  or say that something the app found is no picture. What they said goes before what is found there (`pictures.py`), and the rows inside
  a marked picture are left out of every kind of export.
- A drawing with long internal strokes can resemble a table. A clear strip of paper must separate the frame from
  the drawing, even where a stroke comes close to a tilted rule. The export looks for a large sloping contour or a
  dense field of separate patches in many shades of grey. Text in the grid, connected rulings and ambiguous shading
  keep the table treatment.
- A ruled table (rules in both directions; the sides can be open) is a Word table, as section 10 asks, its first column on the right. A
  cell over several columns or several rows is one cell: no rule parts it from the next. A rule that goes only from one upright rule to
  another counts, but a line under a word does not. In the text file a row is a line, with ` | ` between the
  cells. heocr gives the words of the cells; `reading/_tables.py` puts them in the page's text, a row to a line, or a line for every
  printed line of a cell. A cell over several rows has a line of its own. Nothing about the table is saved with the page: the export finds the rules on the scan again (`tables.py`) and
  sees which word stands between which (`export/_tables.py`). In a draft made before beta.38 the places of the words are only guessed;
  such a table stays text until its page is read again.
- When most cells of a table were not read, a red mark `טבלה 12 קובץ 4` (`TABLE_MARK`) says that a table is to be typed there, also when
  pictures are not marked. With the pictures themselves, the table is cut from the scan like a picture.

Look-alike letters of other scripts inside a Hebrew word (an Arabic waw for a vav, a Cyrillic letter) are replaced by the Hebrew letter when the match is unambiguous; any other foreign-script letter stuck to Hebrew, or character outside the usual set, is highlighted yellow for a last check. The result of the export has an `odd` count of such characters.

### Mark a passage for the Ben-Yehuda Word export

Choose **Select lines**, then the numbers of consecutive lines on one page. Choose an alignment and **Frame selection**. Each line stays editable in a single bordered Word cell. To centre just the title, select that line within the frame and apply its alignment. **Clear marking** returns the selected lines to automatic detection. Undo restores the previous selection's formatting. This mark does not change the words, line kinds or other export formats.
