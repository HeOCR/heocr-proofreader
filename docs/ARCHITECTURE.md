# Architecture

HeOCR Proofreader gives a volunteer who proofreads a scanned Hebrew book a first draft, and shows exactly where to look. Several readers read each page, the app compares them, and the proofreader decides.

Three rules stand above everything here:

1. **Faithful to the print.** Old spelling and printing errors stay. No reader, rule or export "corrects" the text.
2. **Nothing leaves the computer unless the person asked for it.** The app works fully without a key and without consent to donate.
3. **The proofreader's work is never lost or overwritten.** Every change is on disk before the window shows it, and a draft that is made again leaves everything the proofreader touched.

## The parts

| Package | Part | What it does | Owner |
|---|---|---|---|
| `model.py` | – | the data: book, page, reading, text, weights | architect |
| `store.py` | – | a book's folder; the only code that reads or writes it | architect |
| `parts.py` | – | what the parts promise each other | architect |
| `workflow.py` | – | who reads what, when; everything the window may ask for | architect |
| `editing.py` | – | the proofreader's changes to a page's text | architect |
| `settings.py`, `net.py`, `app.py`, `smoke.py` | – | the person's settings; the network guard; start; the packaged app's test | architect |
| `intake/`, `reading/` | A | pages from PDF, images and Word, spreads cut in two; heocr on this computer, with the words' places | worker A |
| `deciding/` | B | one text from several readings; pasted books matched to pages; learning the weights | worker B |
| `services/` | C | Gemini and Claude with the person's key; the keychain | worker C |
| `window/` | D | what the proofreader sees and does | worker D |
| `export/`, `donation/`, and `endpoint/` at the root | E | Word; proofread pages sent with consent; the Cloudflare endpoint | worker E |

A part owns its packages, `tests/<package>/` and `docs/<package>.md`, and **changes no other file**. So two parts never touch the same file. When a part needs something else changed (the model, a dependency, the CI, the strings of another part), it says so in its PR and the architect does it.

The parts' first versions in this repository are small but real: the whole app runs. Each part replaces its package without changing what `parts.py` promises.

```
            scans                 heocr            Gemini, Claude, pasted text
              │                     │                        │
           intake ── scan.jpg ── reading ── Reading ── services
              │                     └───────────┬────────────┘
              │                              deciding ◄── weights ── learn ◄─┐
              │                                 │ PageText                   │
              └───────────────► window ◄────────┤                            │
                                   │ changes    ▼                            │
                                   └────────► store ── "page done" ──────────┤
                                                │                            ▼
                                             export                      donation
```

Arrows between parts always go through `workflow.Session`. No part imports another part.

## The data

`model.py` has the classes and their comments; this is the idea.

- **Book**: title, source files, the pages' ids in reading order, the two questions (public domain, where the scan is from), the instructions, the families of readers switched on, the cap.
- **Page**: which source page, its cut and its turn, and its state: `new → reading → ready → open → done`.
- **Reading**: what one reader saw on one page: lines of words, a kind for each line, a place for each word when the reader knows it. Never changed afterwards.
- **PageText**: the text being proofread: lines of **tokens**. A token records its text, reader choices and mark. A settled token has `by="user"` and `settled_by="word"` for an individual decision or `"page"` for a whole-page review. Older user tokens load as word decisions. `looked` records a reported visit to a place.
- **Lines**: their kind and their paragraphs come from the readings each time the draft is made. Only what the proofreader said is kept: a kind with `by="user"`, and `starts`, which is their word on whether a paragraph begins there. `paragraph` is counted from both by `model.renumber`. So the draft is the same in whatever order the readers answer.
- **Pictures** marked by hand are in `PageText.pictures`, so undo, redo and a new draft keep them. The rows inside one stay in the text but do not count (`pictures.shown`): they are not exported, donated, learned from or asked about. `page_view.in_picture` has their ids. A version before beta.38 opens such a page, but drops the marks when it saves it.
- **Weights**: how often each reader was right, by kind of print, letters and niqqud apart. Only counts.

**Places** are fractions of the page's own `scan.jpg` (0 to 1, from the top left), never pixels.

**Families.** `heocr`, `gemini` and `claude` have one vote each, however many readings a family has. Reader ids: `heocr`, `heocr-n2` (the neural reader, with niqqud), `gemini`, `gemini-pasted` (text the person copied out of Gemini), `claude`. Pasted text is Gemini's vote. On a page that has it the API isn't asked, unless `book.api_despite_paste`.

**Who is shown.** Where families differ and there is no majority, the text shows the family whose reader weighs more for this kind of print, and every difference is marked. So with two families it's always the heavier one. The weights start like this, and the proofread pages of the book change them, so a book can turn the order round:

| Kind of print | Leads at the start |
|---|---|
| `old`, and literature printed before about 1950 (choose `old` for it); `pointed` | `heocr-n2` |
| `modern`, `unknown` | Gemini |

With three families the majority decides, and the place is marked softly. The starting order rests on ten pages of one book, so few proofread pages must be enough to change it. When `heocr-n2` isn't there, Gemini leads everywhere at the start.

**The folder** of a book is described at the top of `store.py`.

**A page from a newer version.** `text.json` may hold names this version doesn't know, on the page, a line, a word, a choice, a note or a picture. They are kept in `newer` as they came and written back with every save, also when a draft is made again or an edit is undone (`model.keep_newer`). If a new reading would leave no place for one of them, the page stays as it is, and one quiet line on it says so (`reading_left_out` in the page's view). If a typed text is brought in and has no place for one, the page as it was is kept beside it and offered like another computer's text. So a version that adds a name needs no more than that, with two rules:

- A name that says something about a word's letters must be checked against the letters when it is read: an older version may have changed the word and left the name.
- A change to what a known name means, or to the form of its value, counts `model.SCHEMA` up. An older version then shows the page and refuses to save it (`newer_page`).

## Who does what when

`workflow.Session` is one open book. Each local reader has its own worker and can deliver a draft while the other reader runs. Three workers serve the optional online readers. Donation and weight updates run on separate workers.

1. `intake.create_book` copies the files and makes the pages. Nothing is read until a Session is open.
2. `show(page)`: this page and the next 4 are read. Once the visible scan is available, the next scan is prepared locally even if its reading is still pending. `read_all()`: the rest too.
3. Each answer is saved as a `Reading`, and `deciding.decide` makes the page's draft again from all good readings. A refusal or a failure is saved too: the window shows it, and the others go on.
4. `edit(page, change)` is one change by the proofreader. The old text is kept for undo.
5. `done(page)` marks the page, teaches the weights (once a page), puts it in line for the donation when both the consent and the book allow it, and returns the next page.

**Later readings and the lines.** A new answer makes the draft again, with the readings' lines. Once the proofreader has inserted, split, joined or filled a line, the page is `PageText.shaped`: its lines stay as they are, and the new answer brings only its words, its choices and its marks, and lines that nobody had (`deciding/_refresh.py`).

**Weights after a finished page.** The book re-votes saved unfinished drafts in the background, beginning with the next page. It updates matched, untouched slots and keeps the layout, visits, notes and undo. An open page keeps the weights it was opened with until the proofreader leaves it. If navigation reaches a draft before its background vote, `show` finishes the vote before returning it. No reader is called again.

The book uses the starting weights for letters and punctuation. It learns niqqud from checked words in pointed print. A reader pair has to pass a two-sided exact sign test, with one comparison outcome per word and a 5% threshold across the pairs on the page. The book then counts the supported readers' disputed point votes. A new point vote uses the learned evidence only when every opposing pair in that contest has been checked this way. Earlier letter and pointing totals can still be read from the book file.

Before teaching a new finished page, the book compares differing starting and learned drafts against the checked text, including splits and omissions on whole-page checks. If the learned vote makes more errors across the last three such page checks, drafts use the starting weights. The book still collects its counts and tests the learned vote on later checked pages. Undoing a finish removes its counts and its check.

A paid reader estimates the maximum cost of its initial request. The Session skips the request if it would pass the book's cap and tells the window (`over_cap`). A Gemini reader that hits its output limit reports the first charge and asks the Session to reserve both parts before sending either.

### Changes (`Session.edit`)

| Change | What it does |
|---|---|
| `{"do": "choose", "token", "choice"}` | take the choice with this number |
| `{"do": "choose", "token", "choice_text"}` | take the displayed text after a reader refresh, or return `stale_choice` if it has disappeared |
| `{"do": "choose_run", "tokens", "texts"}` | one answer for a run: words in a row that only the typed file has, or only the scan (`runs` in the page's view). `texts` is the whole run as typed, or as read. `stale_choice` when the run is another one now |
| `{"do": "type", "token", "text"}` | type it (several words are fine) |
| `{"do": "type_all", "token", "text"}` | type it here and apply it to matches on the same page, comparing Hebrew consonants independently of niqqud and keeping surrounding punctuation |
| `{"do": "replace_word", "query", "text"}` | replace whole-word matches on a page. `token` and `occurrence` select one hit |
| `{"do": "read_page"}` | settle the displayed page and finish it in one undo step |
| `{"do": "confirm", "token"}` | it's right as it stands |
| `{"do": "remove", "token"}` | it isn't printed; the empty place stays and can be filled again |
| `{"do": "insert", "after" or "line", "text"}` | a word after a token, or at the start of a line |
| `{"do": "line", "line", "text"}` | the whole line, from a choice of `line_choices`, typed or pasted (points kept as they are; direction marks dropped). A word changed in its place keeps its place on the scan; words that went are kept as deleted (hidden) places, so the page still counts them |
| `{"do": "delete", "token"}` | a word or stray letter that isn't printed: unlike `remove`, no empty place is shown (`settled_by: "deleted"`) |
| `{"do": "delete_line", "line"}` | a line that isn't printed (a smudge read as letters): all its words are deleted; undo brings it back |
| `{"do": "kind", "line", "kind"}` | heading, verse, footnote, … |
| `{"do": "frame", "lines", "align"}` | one editable border around consecutive lines for the library Word export. Use `start`, `center`, `both`, `end`, or `print` to take each line's side from its place on the scan, and an empty string to clear the mark |
| `{"do": "paragraph", "line", "start"}` | a new paragraph (stanza) starts here, or not; on a page's first line: it goes on from the page before, or not |
| `{"do": "insert_line", "line", "where", "text"}` | a line nobody read, `"above"` or `"below"` this one; with `"line": null` the page's first line, also when nothing was read |
| `{"do": "split_line", "line", "after"}` | two lines, the second one begins after this token |
| `{"do": "join_line", "line"}` | this line and the next one become one |
| `{"do": "note", "token" or null, "text"}`, `{"do": "edit_note", "note", "text"}`, `{"do": "unnote", "note"}` | add, edit or remove a private remark |
| `{"do": "picture", "box", "picture" or none, "instead" or none}` | a picture is here on the scan: a new one, or `picture` (its id) moved. `instead` is the old place of a box that `found_pictures` gave and that was moved |
| `{"do": "no_picture", "picture" or "box"}` | no picture is here: one marked by hand goes, or the export's own find at this place is not used |
| `{"do": "undo"}` | back one change |
| `{"do": "redo"}` | put back the change the last undo took back; any other change, a finished page undone, a new vote or a change from another window ends what can be put back. `page_view.redo` says whether there is one |

`page_view.stats` counts words (`editing.page_stats`): `flagged`, the places the
draft marked (`Token.flagged` keeps the mark once a place is settled); of those,
`fixed` (changed), `kept` (settled as they were) and `left` (still marked); and
`unflagged`, words changed, removed or added where nothing was marked. Each
finished page adds a row to the book's `history.jsonl`; `Session.history()`
sums them by working session (a page finished again counts once, in its latest).

`page_view.review` contains `places` (with token and line IDs and each place's
kind), an `unseen` count, and a `required` count. An unread line or an empty
marked place backed by a measured scan box requires its own decision.
`looked(page, tokens, revision)` records cursor or scan visits independently
of decisions and undo. The result gives the accepted draft revision as
`looked_revision`. For an older revision the visit is ignored and this field is null.
The `read_page` edit rejects outstanding required places. It saves the
finished snapshot, and undo restores the previous page state and marks,
subtracts the page's own learning if it was new, and removes its pending
donation. A donation whose request has started can finish.
Pass the revision returned by `page_view` with `read_page` to require the
same draft the person saw. The bridge returns `bad_change` with the distinct
reason `unread_places` or `stale_page` for these outcomes.

### Events (the workflow tells the window)

| Event | Data | When |
|---|---|---|
| `progress` | `page`, `reader`, `stage`, `line`, `lines`, `round` | how far a reader is with a page (`parts.Progress`). `lines` is null in a stage without a count. `page_view.progress` has the last one of each busy reader. |
| `page` | `page` | something about this page changed: a reader started or answered, the draft was made again. Ask for `page_view` again. |
| `over_cap` | `page`, `reader` | a service was not asked, because the cap would be passed |

### Codes

Parts never write sentences for the person. They give codes, and the window has the words, in Hebrew and English.

| Code | Where | Meaning |
|---|---|---|
| `not_supported`, `no_pages`, `unreadable`, `encrypted` | `create_book` | the file can't be opened as a book |
| `disk_full` | `create_book`, the window, for any file | the drive is full: free up space and try again |
| `line_changed` | `Session.edit`, a line sent with `was`, its text when the editor opened | the line is another one now; nothing was saved |
| `newer_page` | `Session.edit`, `Session.set_split` | a newer version saved the page with a higher `schema`; nothing was saved |
| `page_open` | `intake.set_split` | a page was already worked on; `Session.set_split` shares its work between the halves instead |
| `cut_turn`, `cut_typed`, `cut_other_text` | `Session.set_split` | a page that was worked on can't be turned; can't be cut in a book with a typed text, or while it also has a text from another computer |
| `cut_elsewhere` | `Session.edit` | another window cut or joined the page; nothing was saved |
| `cut_changed` | `Session.undo_split` | a page was worked on after the cut; joining keeps that work |
| `file_open` | `export_docx` | the Word file can't be replaced: it's open somewhere |
| `export_cancelled` | the window's exports | the person cancelled; no file was written |
| `not_read_yet`, `read_first`, `no_such_place`, `bad_change` | `Session` | too early, or the place is gone |
| `no_key`, `no_model`, `no_tesseract` | `Reader.ready` | the reader can't be used now |
| `model_fallback` | an `ok` local Reading | the requested model was unavailable and a different model read the page |
| `safety`, `recitation`, `refused` | a `refused` Reading | the service won't read this page (its filter; "too close to a known text"; any other refusal) |
| `bad_key`, `no_quota`, `no_network`, `slow`, `busy`, `bad_answer`, `bug` | a `failed` Reading | the service didn't answer usefully |
| `unreadable`, `no_model` | a `failed` Reading | the scan can't be opened; a model the reader needs is missing |
| `letters`, `points`, `missing`, `extra`, `split`, `paste_disagrees`, `one_family` | `Token.why` | why a place is marked: the letters differ; only the niqqud; a reader lacks the word; only one reader has it; one word or two; pasted text and the API disagree; only one family read the page |
| `page_cut` | `Token.why` | the row crossed the cut of its page, or had no place on the scan: is it on the right page? |

A part that needs another code asks for it in its PR.

## The network

`net.install()` refuses every connection of the process. A part connects only inside `net.allowed("the.host")`, which holds for that thread, that host and port 443. There are four such places in the whole app: Gemini, Claude, the donation, and the check for a newer version (`updates.py`: GitHub's list of this app's releases, at most once a day, only after the person said yes in Settings; it sends nothing about the person or their books, and never downloads anything). `grep -rn "net.allowed" src` shows them.

## The donation

- `workflow.set_consent(settings, "yes" | "no")` is the one way to change the consent, with or without an open book. "no" deletes what waits before it returns (`donation.forget`).
- The consented payload contains the page image, line text and layout, print type, optional title, versions and random page, book and contributor codes. It includes the local OCR draft and action log with per-action source tags. Page note text stays local. See [donation.md](donation.md) for the format and safeguards.
- Who changes the words or the fields changes both in the same PR, and counts `settings.CONSENT_VERSION` up. A yes to older words is asked for again. Owner's exception, 22 December 2026: the sentence about random codes was corrected within version 4. The older one named only the contributor code, while the page, the book and the kind of print were sent too. What is sent did not change, and nobody is asked again.
- A page settled through `read_page` is a finished page under the same consent. The local finished snapshot used to prepare the donation retains `settled_by` and `looked`; the consented payload sends the existing line text and layout fields.
- The endpoint stores no time, address or header of its own. R2 notes the moment of each upload, which can't be switched off; only the account's owner sees it, and the privacy text says so. A Worker's binding to a bucket can always read: so the bucket is private, holds nothing else, and the Worker has no route that reads.
- The endpoint checks a picture's structure and size, not every pixel. Whoever works with the donated pages decodes them as untrusted files.

## Paragraphs over two pages

Word and `page_view.continuation` use the same decision on the printed body rows. An explicit `starts=False` continues a matching prose paragraph or stanza and `starts=True` starts a new one. With `None`, only prose can continue. The last line must fill its column, the opening must be flush, and a colon or dialogue dash ends the paragraph at the boundary. After sentence punctuation, continuation also needs evidence of indented paragraph openings on the adjacent pages. The window presents the decision on the first body line and saves an override when the proofreader changes it.

## Testing

**Nothing that a test opens may take the focus.** People work on the computers where this is tested. `scripts/smoke_app.py` reads the made-up book without a window, and then loads the window hidden (`window/check.py`, `HEOCR_PROOFREADER_WINDOW_CHECK=<file>`). On a Mac pywebview calls the app to the front even then, and the check blocks that. To look at the window itself, run `scripts/preview_window.py` and open its address in a headless browser. It gives the app its own settings and an empty library, so it never opens the books of the person at that computer.

- `tests/madeup/` is an invented book of three pages: a spread (with a heading, prose, a footnote and a printing error) and a poem with niqqud. It has the printed text with every word's place (`truth.json`), each reader's answer with planted mistakes, and the whole text as pasted from Gemini. `scripts/make_madeup.py` makes it.
- `tests/support.py` opens it in a Session with readers that answer from those files, so every part can be tested without heocr, a key or a network.
- `tests/test_workflow.py` takes the book from the scans to Word through all the parts. **It stays green and unchanged in every part's PR.**
- The packaged app does the same with its own heocr (`smoke.py`), on macOS and Windows, in every PR.

Test text is invented. No text, scan or name of a real book, proofreader or project goes into this repository.

### Checking a finished book again

After the first pass the book menu and completion dialog can start a second pass. The optional
`second-pass.json` holds only the IDs still to check. An empty list ends the pass. The ordinary bookmark
resumes it, falling back to the first unchecked page. A new pass starts a fresh undo history.
Editing a checked page in this pass puts it back on the list. Its first-pass state remains done and
export uses the latest saved text. Checking it again replaces the finished snapshot and follows the
usual donation rules only if the page changed. Older versions ignore the checklist.
