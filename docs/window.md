# HeOCR Proofreader window

The scan is on the left and the transcription is on the right. Select a word in either pane to locate it in both. A dotted underline marks a soft disagreement. A blue ground and solid underline mark a strong one. Open a place to see its readings beside the enlarged scan in a band under the line. The two panes stay aligned while the band is open. Drag the divider to make either pane wider. Use the scan controls to zoom and drag the scan to pan.

| Key | Action |
| --- | --- |
| Tab / Shift+Tab | Move between controls. On a selected word with its choices open, Tab skips that word. |
| Enter | On a word, open its band. With a marked word’s band open, confirm or save and move to the next mark. On the transcription pane, go to the first mark or finish if review is complete. |
| Left / Right | Move through the words in the transcription. On the divider, change pane widths. |
| Home / End | Move the focused divider to its limits. |
| Left / Right, Home / End | With a page card focused, move between cards. Press Enter to open the focused page. |
| Ctrl+F / Cmd+F | Open book search and page-number navigation. |
| Left / Right | Adjust the cut when the scan dialog’s slider has focus. |
| 1–4 | Choose a numbered reading when the word’s choices are open. |
| Printable character / F2 | Start typing a replacement, or focus the existing replacement field with F2. |
| F4 / Alt+L | Open readings and options for the current word’s line. |
| Escape | Close the choices or cancel the confirmation dialog. |
| Ctrl+Z / Cmd+Z | Undo the most recent change on this page. In a text field, undo typing. |
| Ctrl+Y, Ctrl+Shift+Z / Cmd+Y, Cmd+Shift+Z | Redo: put back what undo took back. A new change on the page ends it. Also the button beside Undo. |

The word and line editors open under the line at work. The line band's readings and structure tools expand separately. Line numbers open the line’s readings, kind and paragraph options. On the first line, the paragraph option becomes **Continue from the previous page**. The line is indented as the beginning of a paragraph unless that is ticked.
A dash shows that Word export will use the print and punctuation to decide.
Use the page or word note button for an annotation. The Page done button saves the page and opens the next. It asks for confirmation when strong marks remain.

Readers shows how each reader did on the open page and offers retries. The cost cap applies to the current book. For whole-book reading, Stop reading the rest of the book leaves the current page and the nearby reading queue running. Under Service keys, the app clears the password field when you save and displays the result of the key check. Paste text from Gemini accepts pasted text or a Word `.docx` for one page or a whole book and lists the pages it matched.

Choose the scanned PDF and typed Word document in either order. You can replace
either file before choosing **Compare files**. Open a scan alone directly, or use
**More ways to open a book** for folders, text files and the two consecutive pickers.

The library uses each book’s saved page, completion count and last-opened time.
Older books start showing the opening time after you next open them. During import,
the opening screen shows the number of pages already found.

New books open with their filename and unknown rights and print type.
Choose the title or **Book details** to edit those fields. A new comparison
shows progress and opens the first difference. Reopened books resume where
you left them. Check the page matches when the app flags uncertain alignment.

After the first successful whole-book save, a quiet invitation opens the
donation terms only if you choose it. Closing the invitation or the terms
records no consent. Contribute and Settings keep the same terms and choices.
Settings also holds the optional daily update check. It also holds the transcription face, size and interface language. The language, transcription size and divider position are saved between launches.
The transcription toolbar starts at 18 points. Its size menu offers 14–36 points,
Fit to pane, Frank Ruhl Libre and Noto Serif Hebrew. Ctrl/Cmd+− and Ctrl/Cmd++
change the transcription size. Fit chooses 18–24 points and lets lines that cannot
fit at 18 points wrap. The working zoom and divider do not change with page layout.

When OCR misses a typed word, the comparison shows its neighbours in the typed
text and says that the position on the scan is approximate. A kept word is
reported as kept. The choice for an unread line lets the proofreader leave
the file alone even when there is print on the scan.

When comparing a typed file, the choices show the words that will be kept,
added, removed or substituted. Keys 1–3 and Undo work as before. The toolbar
counts outstanding checks across the book, grouping repeated choices. Hidden
punctuation and vowel marks are listed separately on the page. Checking the
differences leaves full-page sign-off to the reader. Open **Full text** for
the button or use the usual explicit shortcut.

**I've read this page** asks before settling remaining strong marks and takes
you to the next unfinished page. An unread line or measured empty place must
be resolved individually. The saved-page message offers a way back, where
Undo restores the prior draft and completion state.

For a typed Word document the save dialog counts pending differences, unmatched
pages and pages explicitly marked as read separately. It saves a corrected copy
and a separate change list. **More save options** opens the format selector.

For other books, Save as Word shows the number of unfinished pages and remaining strong marks before you pick a destination. The same dialog reports the counts from the saved file. In the preview the Word file is saved beside the temporary fixture book.

From the transcription, press **Ctrl/Cmd+Enter** to mark the page as read. Save an open correction first.

Open **Help and keyboard shortcuts** in the book menu for short help topics with a search field, the shortcuts, and the number associated with each line kind. It works offline. In the Hebrew interface a button also opens the guide with pictures on heocr.org in the browser. The topics are in `window/ui/help.json`, in both languages. A button is named there by its key in `strings.json`, as `{applyCut}`: when its label changes, the help changes with it, and when the button is gone, `tests/window/test_help.py` fails. An element with `data-help="two-pages"` opens the help at that topic.

A scan as wide as an open book that was not cut says so above the page until someone cuts it, presses **This is one page**, or corrects its text. After three such answers in a book the window stops asking there; the third time, the message says so. The button above the scan still offers the cut. When all pages are done, the book completion dialog shows the completed pages and the donations recorded on this computer. After saving a Word document, **Show in folder** reveals the file.

A long book takes a while to save. The file has each page as it was when the saving began. Meanwhile every button works, and the
export dialog can be closed; a line at the bottom then says where the file was saved. One file is saved at a time. The dialog
shows how far it is, also when it is opened again, and **Cancel saving** stops it: nothing is written, and an older file with that
name stays as it was. The same happens when the book is removed, or a scan is cut again, before the file has all its pages.

## Editing lines

A marked unread line opens a line field and enlarges its place on the scan.
Enter saves the line. Use **No text here** or Alt+X if the scan has no text
there. Escape closes the field, and Ctrl/Cmd+Z undoes a saved edit.

Closing the window with typed text that is not saved is refused once, with a line that says so. Closing it again closes it
without saving. The page tells the app about such text as it is typed, because the app can't ask the page while closing.

Open a line by its number. Use
**Add, split and join lines** for the controls. With focus on a line or word,
Alt+Up inserts above and Alt+Down inserts below. Alt+Enter splits after the
focused word. Alt+J joins the line with the next line. On an empty page, use
**Add a line**, or focus the transcription pane and press Alt+Down.

Choose a line type by opening its line number and clicking the type. You can
also use Alt+1 through Alt+7 from the line or a word on it, in this order:
text, heading, verse, footnote, page number, running head, caption.
To apply a type to several lines, turn on **Select lines**, choose their
numbers with the mouse or with Tab and Space, then choose the type once.
One Undo restores the previous types of every line in that selection.

## Preview

From an installed checkout run `python scripts/preview_window.py`, then open the printed loopback URL in a browser. It opens the invented fixture through `tests/support.py`. Use `--home` to see the opening screen or `--consent unasked` to try the library before choosing whether to donate. The preview keeps its preferences in memory and uses no real service keys or donation. Stop it with Ctrl+C to close the session and remove its temporary book. The desktop window embeds the same HTML, CSS and JavaScript in the system web view.

The offline window embeds the approved Noto Sans Hebrew, JetBrains Mono, Frank Ruhl Libre and Noto Serif Hebrew WOFF2 subsets. Their SIL Open Font License files are in `window/ui/fonts`. The page counter opens search and page navigation, and the line below the toolbar shows book completion and the current page.

## Large-book preview

Run `python scripts/preview_window.py --home --pages 300` to try 300 already-read pages. Pages after the third repeat the invented poem. Search finds words in the available text with or without niqqud and opens the matching word.

In Find, choose **Unfinished pages** to go to the first unfinished page or see up to five pages with the most remaining marks. Counts include both strong and soft marks. Ties keep page order. During a second pass the list uses the pages still to revisit.

Choose **Pages with my notes** to see the first few words of each private note in page order, including finished pages. Choose a result to open its page or go straight to the marked word. Printed footnotes are part of the book and stay out of this list. The list is built on request and cleared when Find closes.

Five repetitions on an Apple silicon Mac in Chromium at 900 × 600 gave these medians. Opening and jumping were measured from the action through image load. The strip was measured for two animation frames after scrolling to page 250. The previous layout used the page card for the jump, and the new layout used the page-number form.

| Action | Before | After |
| --- | ---: | ---: |
| Open the book | 1,325 ms | 1,327 ms |
| Jump to page 250 | 60 ms | 55 ms |
| Scroll the strip to page 250 | 17 ms, 9 cards rendered | 1 ms, 7 cards rendered |
| Search the whole book, first query | — | 1,170 ms |
| Search again with the same book open | — | 44 ms |

For the redesign, five headless Chromium runs at 900 × 600 opened a 400-page invented book and jumped to page 375. With the Mac shared and the test process running at low priority, the median was 5,151 ms to open, 424 ms to jump, 4,197 ms for the first search and 266 ms for a second search in the open book. The nearby list rendered 11 cards. Resolving model type hints once per class removed the repeated reflection that made the original 400-page run exceed its 30-second timeout.

## Licences and credits

The last row in Settings opens the offline credits. Search covers names, attributions and licences. Choose a licence tag to read its summary, bundled text and related notices. The return button goes back to the tag. In the search field, Escape clears the query first. The next Escape goes back to Settings and focuses the credits row. External links open in the system browser when chosen.

The credits use the app's packaged notices, model inventory, font licences and third-party audit. The training groups come from the model notices and n2's source list. A checkout without installed model notices still shows the app, fonts and available software inventory.

## Book corrections in beta.15

Use Ctrl+F or Cmd+F from the transcription, including its word editor. Save or cancel unfinished typing first. Choose a page or the whole book. Search covers available transcriptions and reports how many pages have text. A phrase stays within a printed line. Use **Show more matches** after the first 50. **Replace all** includes the remaining results, with one undo on each changed page.

Whole-word comparisons ignore niqqud without changing the stored text. Selecting a single word finds it beside a maqaf or hyphen. Selecting a complete compound keeps its separator significant. Hover over a word or reading to identify dashes. The editor also shows the character names and code points as you type.

The size menu changes the display font. Print type controls the local reread. To label a printed footnote, click the line number and choose **Footnote**. Page and word notes are separate editorial comments.

## Checking the next search result

Open a result to see its word beside the scan. Keep it or edit it as usual. Press **Ctrl+G** (**⌘G** on Mac) or choose **Next search result** in the book menu. This moves forward from the last result you opened, even after a correction removes that match. It visits each matching word box once, including a box containing several matches. It stops at the end of the chosen page or book. Open Find again for a new search. The search position lasts only in the open book.
