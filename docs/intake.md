# Intake

Intake copies PDF, Word and image sources into the book and creates page records. Scans are rendered on demand. Word pictures follow their order in the document, and multi-frame TIFF images become separate pages. Image names are sorted numerically. EXIF orientation is applied before cropping.

PDFs and images use the same automatic cut. A dark binding needs a sustained shadow with a visible opening or a curved shadow where the leaves meet the background. A faint fold can qualify when both edges independently show a change in the shadow. A flat scan needs a clear strip from edge to edge and two separate footer marks consistent with page numbers. An ambiguous page stays whole, even when its shape suggests a spread. The proofreader can adjust the cut or keep the page whole, and the right half comes first when split.

## Cutting a page that was already proofread

The window cuts such a page too (`recut.py`, `Session.set_split`), and nothing is read again:

- Every row goes to the half it is on by its place on the scan, in the order it had, with its words, corrections, kind and frame. Notes
  go with their word, a note about the whole page to the right page, and a marked picture that crosses the cut becomes two.
- A row read across both pages is divided between its words. It is marked for a look on both pages, and so is a row that goes over the
  cut, and one without a place on the scan, which goes where the row before it went.
- A finished page stays finished where nothing is marked, and is open again where something is.
- **Keep whole** joins the halves, the right one's rows first, with all that was done since; a divided row is one row again. Another cut
  moves the rows that are now on the other side to their height there, and marks them.
- **Undo** takes the cut back in one step, until something is corrected after it. The pages as they were are never deleted or moved:
  the new ones have names of their own (`p0001-2r`) and are whole on the disk before the book lists them. Only the replacing of `book.json`
  makes the cut, so a stop or a full disk at any moment leaves the pages before it or those after it.
- Windows that have the same book open write one at a time. The cut is made only if no file of the pages changed since they were read, and
  else with what the other window saved. A window that still shows a page that was cut can't save in it, and says so (`cut_elsewhere`).
- A correction that another computer made on the old page and that a synced folder brings after the cut is told of, and can be read beside
  the book (`Store.late_texts`). It is never put in by itself. `cuts/<n>.json` remembers each old page's text for that.
- It is refused when the page is to be turned as well, in a book with a typed text, while the page has another text from another
  computer, and while one of two halves that are to be joined was not read yet.
