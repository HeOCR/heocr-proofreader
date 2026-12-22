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
- Scans larger than the typed file (a title page, blank leaves): skip by page range (this release has it for export).

## Defaults until they answer

Each is a choice the reviewer can change without a new version.

| Question | Default | Where to change it |
|---|---|---|
| A difference only in niqqud, punctuation or ו/י | a soft mark, looked at after the others | Settings → Reviewing a typed file (soft, strong, none) |
| The corrected file | the typed file itself, its styles kept; only changed letters are written | Settings → Reviewing a typed file |
| The list of changes | Word table | Settings → Reviewing a typed file (Word, CSV, text) |

## How it is built

1. Library → "Review a typed file": the scan, then the typed file (.docx or .txt). The typed file is read at once, so one
   that can't be laid over is told before a book is made. It waits in the book (`transcription/pending.*`,
   `transcription/review.json`); the book is read whole, and once every page has a reading the typed file is laid over it
   (also when the book is opened again after the app was closed). A banner says which of the three it is: reading, laid
   over, or could not be laid over (then the menu's import still works).
2. The word editor calls the two sides "typed" and "print"; small differences follow the setting above.
   A change of that setting changes marks only, and undo still works after it.
3. When another reading of a page comes in after the typed file was laid over it, the page keeps its words, their order and its
   lines: they are typed, or the reviewer's. The new reading only changes the other choice and the marks, and a word that
   nobody had read before is a suspect. The typed file is matched to a page only once.
4. Export → "The typed file, corrected", and the list of changes beside it (`docs/export.md`).
