# Reviewing another proofreader's work

Status: built (library → "Review a typed file"), on the defaults below until the editors who asked for it answer. Requested by volunteer editors at Project Ben-Yehuda.

## What people want

A volunteer receives a scan (a PDF or pictures) and a finished typed version (a Word file) made by someone
else. They want to check the typing against the scan without retyping: see each place where the typed text
and the print differ, decide who is right, and save a corrected Word file, plus a list of what they changed.

## What exists

- `import_transcription` (beta.23) lays a whole-book transcription over the pages HeOCR has read. The typed
  words become the draft, and only where they differ from the reading is a place marked.
- `import_reference` compares a whole-book reference text with the reading without changing it.
- Word files are read by `window/word.py`; the proofreader's own edits are never overwritten (`by="user"`).

So the engine already does the hard part. What is missing is a mode that starts from the pair, not from the scan.

## Proposed flow

1. **Open for review** (library, next to "Open a book"): choose the scan (PDF or pictures) and the typed Word
   file in one dialog. The book is created from the scan; the typed file is imported at once with
   `import_transcription`.
2. The book is marked `review` in `book.json`; the reviewer sees a banner "Reviewing: the typed text is the
   draft". Differences are the only strong marks; agreed words stay quiet, so a page with no differences is
   one click.
3. Each difference shows two choices, **typed** and **print**, as the word editor already does with two readers.
   The reviewer's choice is kept as `by="user"`.
4. Export: the usual Word / Ben-Yehuda export of the corrected text, and a **change list** (page, line,
   typed → print, who decided) as a second file, so the original typist can see what was changed.
5. Footnotes, bold and superscript in the typed file are kept as marks, so the export does not lose them.

## Faithfulness

Nothing corrects the typed text on its own. The tool only points at places where the scan and the typing
differ; spelling, punctuation and niqqud follow the print or the reviewer's choice.

## Open questions for the editors who asked for it

- Should a difference only in punctuation or niqqud be shown, hidden, or shown after the others?
- Is the change list wanted as Word, CSV, or text?
- Should the typed Word file's own styles (headings, paragraphs) be kept as they are, or rebuilt by the Ben-Yehuda export?
- Scans larger than the typed file (a title page, blank leaves): these images are told and get no typed text (see "Which
  text is on which image"). Should such pages also be left out of the finished-pages count?

## Defaults until they answer

Each is a choice the reviewer can change without a new version.

| Question | Default | Where to change it |
|---|---|---|
| A difference only in punctuation | a soft mark, looked at after the others | the switch above the list, or Settings → Reviewing a typed file (soft, strong, none) |
| A difference only in niqqud | a soft mark on a page where most words are pointed, none on others | the switch above the list, or Settings (by the page, every page, none) |
| The corrected file | the typed file itself, its styles kept; only changed letters are written, and letters that the proofreader raised are raised | Settings → Reviewing a typed file |
| The list of changes | Word table | Settings → Reviewing a typed file (Word, CSV, text) |

## Which text is on which image

A Word file is cut into pages by the first of these that it has (`typed_pages.py`, `Session._cut_typed`):

1. **Page breaks**: a hard page break, a section that starts on a new page, or "page break before". Page N goes on image N, also when
   the image can't be read. Where Word itself turned the page while typing (`lastRenderedPageBreak`) is not a page break.
2. **Light-blue marks** on the first words of each page.
3. **The words** read from each image. This is the usual case: Project Ben-Yehuda's typed files are one continuous text.

When there are more or fewer pages in the file than images, the words propose the match, and a banner says how many there are of
each. "Check the match" shows, for each image, how its typed text starts and how the text read from it starts. +1 and −1 in a row
move the text from that image on by one image. The banner stays until the proofreader says that the match is right. It is also
shown when the numbers are the same but the words of several images fit another match much better.

When the file has pages for fewer than half of the images, its breaks are taken as those of chapters, and the words are used. The
banner says so, and the proofreader can still choose the breaks. The same happens when the numbers differ and the words cut the
file clearly better, because a break or a mark was left out and one part holds the text of two images.

**A continuous text** (`typed_words.py`) is cut between the last word found of one image and the first word found of the next. Where
an image was read only in part, or not at all, nobody can tell which words are on which side. The cut is then a guess: images
that could not be read get the text between their neighbours, and otherwise the two images are made about as long as each other.
The banner names every image whose start is a guess, and the table marks it. "Choose the start" shows the typed words around the
start, and a click on the first word printed on the image moves it there. The proofreader can also say that an image has no typed
text. An image with more than ten words that nobody typed is told; a blank one is not.
Page numbers and running heads that were typed too stay on their own image, by those that were read at its top and foot.

**Notes** in the Word file go after the text that refers to them, or on a later image when their words were read there: endnotes
printed together, or a footnote that goes on at the foot of the next page. A note too short to be found goes with the notes
around it.

**A page that the typist left out** (`export/_untyped.py`, `typed_word.with_blocks`) has words on its image, or was not read yet, and has
no typed text. A blank page is not one. It is told three times:

- The window for saving the corrected copy gives the numbers of these pages.
- In the corrected file, between the typed paragraphs where it belongs, stands the page's text as the proofreader left it, between two
  grey lines in square brackets that give its number, when they finished the page or settled something on it. Otherwise there is one
  grey line that the page is missing, and one for several such pages in a row: text that nobody checked never enters the typed file.
  A typed paragraph or table is not cut: when the page belongs inside one, it comes after it, and the line gives the words before
  which it belongs.
- The list of changes has a row for it, which says what became of its text. These rows are not in the number of changes.

A new Ben-Yehuda file is made from the pages themselves, so it has their text as it is on the screen, and only the list tells them.

An image that can't be read shows its typed text with one mark, which asks to compare the whole page by eye. A move never
replaces the text of a page that is finished, or that the proofreader corrected on an image that can't be read: it is refused.
On any other page a correction stays on its image, because it says what is printed there.

The scan can be a PDF, a choice of image files, or a folder of images (in the order of the numbers in their names).

## How it is built

1. Library → "Review a typed file": the scan, then the typed file (.docx or .txt). The typed file is read at once, so one
   that can't be laid over is told before a book is made. It waits in the book (`transcription/pending.*`,
   `transcription/review.json`); the book is read whole, and once every page has a reading the typed file is laid over it
   (also when the book is opened again after the app was closed). A banner says which of the three it is: reading, laid
   over, or could not be laid over (then the menu's import still works).
   Until it lies over the pages, the text side shows three steps with their page counts (reading the scan, finding the typed
   text of each page, marking the differences) and not what was read: our own reading is easily taken for the typed text.
   Then the first page with a difference opens, or the first page that has typed text. Whoever leafed elsewhere stays there.
   A page whose image was read is then shown by a list of its differences beside the scan (`window/ui/differences.js`), each
   with three answers: correct by the scan, the file is right, other. "Show the full text" brings the page's text and its word
   editor. After a page's last difference the main button goes to the next page that has any, and then to the export. A page
   with nothing left is listed as "checked by comparison", not as read: only the reviewer says that they read a page.
2. The word editor calls the two sides "typed" and "print"; small differences follow the settings above.
   A difference in ו or י is one in letters. A difference only in niqqud asks to check the pointing against the scan, beside a
   picture of the word: single points are often missed, and the print need not follow today's usual pointing.
   A change of that setting changes marks only, and undo still works after it.
3. When another reading of a page comes in after the typed file was laid over it, the page keeps its words, their order and its
   lines: they are typed, or the reviewer's. The new reading only changes the other choice and the marks, and a word that
   nobody had read before is a suspect. "The file is right" stays an answer, unless another word is read at that place now: then
   the file's word stays and the place is asked again. The typed file is matched to a page only once.
   A newer copy of the file can be imported over it. What was settled stays, and a place that was corrected in the file the
   same way is done. Where the file now has another word than the one settled here, the place is open again with both, and
   the page says what the file says until someone chooses. A finished page is opened again only when its words changed in
   the file, and are not those of the page.
   "Load the corrected file again", in the list of differences, does this for a typed Word file with one click: the app
   remembers where the file was (on this computer, not in the book) and asks for it only when it is gone. Each image keeps
   its part of the text, also where the proofreader said which. A file with other text is not loaded.
4. Export → "The typed file, corrected", and the list of changes beside it (`docs/export.md`).
