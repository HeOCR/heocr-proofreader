# Donating proofread pages

Donation is optional. The app queues a page when you mark it done, if you agreed to the current consent text and marked the book as public domain. Choosing No clears waiting pages immediately, even with no open book. A transfer already underway can finish.

The app skips lines without text. Since consent version 3 (beta.11) a page carries:
- the page image;
- the corrected text, including line kinds, paragraph numbers, footnote marks and print type;
- the title you entered in the book's details (blank if you left it blank);
- the OCR draft: each machine reading of the page that succeeded, as reader name, family, model version and its lines (text and kind), never the service's raw answer;
- the page's full action log: every change you made, in order (each fix, typing, deletion, confirmation and undo), with its UTC time and source as the app records them in `log.jsonl`. Consent version 4 distinguishes human edits, Gemini choices and choices from other readers. Older entries without a source are marked unknown. When the text has raised (superscript) letters, one more row, `superscripts`, gives their places: the line and the character ranges in it. That row has no time;
- a random book key, so the pages of one book stay together;
- a random contributor code, made once per installation and kept in the app folder;
- the app version, the consent text version and a random page ID. The app keeps the ID locally so a later correction replaces the earlier copy.

A page that is cut or joined after it was sent is another page with another ID, so the service would have the same print twice. The first donation stays as it is, and the new pages are not sent, also when they are finished again. A page that only waits to be sent leaves the queue, and its halves take its place.

Before the image and before the text of a page are sent, the app asks the book whether it still has that page. A page that is no longer in its book is not sent and leaves the queue. While the book can't be read (its drive is not connected, it is only in iCloud or it is damaged) or is not marked as public domain, its pages wait. Where each book is stands beside the queued page, on this computer only.

Removing a book from the library also takes its waiting pages out of the queue, and the question before it says how many there are. Pages already sent stay with HeOCR. A page that is being sent at that moment is stopped between its image and its text; a text already on its way can still arrive.

The app removes JPEG application metadata and comments. Donated scans are capped at 2.5 MB and 3,000 pixels on the long side. Scans already within both limits keep their JPEG encoding. Larger scans use quality 90 or 85, with lower quality or further resizing if needed to fit.

The app never sends the proofreader's comments, the readers' raw service answers, scan sources, book IDs, filenames, paths, prompts, keys or account details. No field names the person: the contributor and book keys are random and are not derived from a name, a file or the machine. The image, text, title and log can contain information printed on the page or entered by the proofreader. The proofreader releases the corrections and the page images under CC0, and HeOCR may keep and learn from all of it, including the action log. Choosing No stops all further sending at once; pages already sent stay with HeOCR (the contributor code lets the project find them on request).

The image and text go in two HTTPS requests to donate.heocr.org (`/v4/page/<id>/scan`, then `/text`; the endpoint also accepts versions 2 and 3). The service counts a page only when its matching image and text are both present. The app stops before starting the next request if you withdraw consent. It retries after temporary failures and skips a page the server rejects as invalid or too large. The endpoint rate-limits by connecting address, keeps that address out of storage, and uses private storage that records the upload time.

Changes to the consent text or the fields sent require a new consent version in settings, the client and the endpoint. The app asks again and discards payloads queued under older versions. Owner's exception, 22 December 2026: the sentence about random codes was corrected within version 4. The older one named only the contributor code, while the page, the book and the kind of print were sent too. What is sent did not change, and nobody is asked again. For version 2, the window should write the explicitly entered title to `Book.donation_title`. The display title is also used for imported books and cannot establish consent to donate a title.

The Contribute buttons (welcome screen and book view) show how many pages were sent from this computer and how many wait, and their tooltip says whether sending is on. The Contribute window lists each waiting page with why: waiting for the current yes, queued, finished but not sent yet, or refused by the server. A refused page has a Try again button, which needs the current yes. The consent rules are unchanged.

## Typed marks (markup version 1)

Proofread text may carry three typed marks: `**bold**`, `^{12}` (a raised number) and `[^1]` with its note on its own line, `[^1]: the note`. A contribution keeps them in each line's text exactly as typed, and a page whose text has any carries `markup_version: 1` (a page without marks has no such field, so the payload stays as before). The training import strips them to plain text with `heocr_proofreader.marks.strip_marks`: bold stars and footnote markers go, a raised number stays as digits, a note line keeps its words. The endpoint must accept the `markup_version` field.
