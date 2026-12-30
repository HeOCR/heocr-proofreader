# Local reading

The local reader keeps heocr's words unchanged and uses `repairs=False`. heocr documents that this disables its repair rules and preserves extracted text; on the made-up poem both settings returned the same printed text, so that fixture alone does not distinguish them. Disabling repairs avoids changes to punctuation and spelling on other pages.

Line kinds and paragraphs are inferred from position, size, indentation and spacing. A short margin line is a running head when a large gap separates it from the other lines or a similar line has already appeared on another page in the open book. An isolated folio can include a pair of decorative dashes. A footnote must start with a printed mark in smaller type set apart from the body. Uncertain lines stay in the text. Word boxes come from gaps in the scan when the number of gaps matches the text; otherwise they are estimates. These inferences can be wrong and the proofreader can correct the text and its structure.

Run `python scripts/prebuild_wheels.py` and install the app dependencies as
described in the README. Then run `python scripts/get_models.py` to download
the four pinned print models and the public n2 weights, licence, notice, and
credits. Setup uses the network. Reading works offline after setup.

The ordinary reader chooses modern-documents, old-print, pointed or
modern-literature according to the print setting. If the requested model cannot
be used, it tries the other print models and then stock Hebrew Tesseract. The
reader panel reports a fallback and the saved reading records the model used.

The n2 reader uses heocr's own bidirectional decoder. Until a heocr release
contains that decoder, the build creates a wheel from the compatible commit
pinned in `tesseract/pins.json`. For local model development,
`HEOCR_PROOFREADER_DEV_N2` can point to authorized weights. The reader checks
the digest if the weights or manifest change.

When installed heocr supports `crnn_word_confidence` ([heocr #349](https://github.com/HeOCR/heocr/pull/349)),
the n2 adapter requests it and attaches scores to matching word offsets after
layout has set their boxes. The word and letter probabilities are saved on a
0–1 scale. Letter margins retain the upstream 0–100 scale. A recognized word
with no confidence leaves those fields empty. The heocr 0.4.x extraction path
works with or without the optional argument.

## Recovering missed lines

After local OCR, the scan is checked for groups of similarly sized ink components
outside the reported line boxes. The same recognizer retries those areas as
line crops. The ordinary reader reopens the same model for the crops, and n2
uses the CRNN already loaded for the page. Nearby ink on the same row can
extend an existing line when the retry also retains its first reading.
Unreadable candidates stay in the draft as boxed, strong review marks. The
mark is editable and is not copied into the text as a word.

When OCR repeatedly fragments the rows of a single column, the reader tries
whole rows measured from the scan. Failed retries preserve readable fragments
or leave one required review place for the unread row. On dense pages, a clear
gutter allows the same check inside each column, including where letters touch.
The local layout keeps unread places visible when ordering the two columns.

To repeat the synthetic coverage comparison, install the print models and use
an OFL-licensed Hebrew font such as Noto Serif Hebrew:

```sh
PYTHONPATH=src python tests/reading/coverage_trial.py --font /path/to/font.ttf --scratch /path/to/scratch
```

The script measures first-pass lines, lines with a matching reading after
recovery, and geometric coverage (which includes unread candidates). It
generates deterministic pages with exact ink bounds and removes those generated
pages afterward. Optional `--trial-images` writes inspection overlays in the
scratch folder without treating those pages as ground truth.

## Historical page layout

Heading recognition requires an isolated line and larger or visibly heavier
type. Verse needs several uneven line ends across a stanza. Paired half-lines
need a stable interior gap and uneven outer ends on both sides. Prose columns
with a few short paragraph endings stay as text. Prose with an
uneven left edge is told from verse by its rows: the next word had no room left
in them. Over the width of the page this holds when hardly a row ends early
other than at the end of a paragraph or as its title, and some rows are wider
than most verse. A short run of wide rows is prose too when some of them
end at the same place at the far left. A poem whose halves fill
the width of the page is known by its white (`reading/_halves.py`): in four or
more rows the left half begins at one place near the middle, with white before
it as wide as a letter is high, and no other white of the rows does so. In
other books the left half begins where the right one ends: then the white
stands elsewhere in every row, but it is as wide in all of them and much wider
than the others of its row. When such halves were read as two columns, they
are joined to rows again only if most of their words stand far apart, if the
white goes to and fro, or if as many rows of the poem were read whole. When
heocr took them for tables without rules, they become rows of the page again.
Rows of which many have digits or Latin letters are a form or a table, not
verse. This is looked for before the shape of the rows is judged, and on a
page with such a poem only runs of uneven rows are verse besides it.
A folio and running title can share a row when the scan shows a clear gap
between the page edge and the title. The head of a periodical has three parts:
the page's number, the title and the issue's number. A number in letters counts
there only after a word that has numbers, as in גליון י״א. A small note block can
start well above the bottom margin when a printed rule or a marked line after
a gap separates it from the body.

Coverage checks ignore clipped fragments, small dirt, and ink inside a large
connected drawing or along a dark facing-page edge. A picture alone does not
add a review mark. Intact print beside a picture or scan edge can still be read
as a crop. Nearby unread regions share one mark when no readable text separates
them.

Large type on its side, such as a quotation between two columns, is found by its
strip on the scan (`reading/_sideways.py`), turned upright and read. It becomes a
paragraph of its own after a finished sentence of the text to its right. When fewer than
six in ten of its letters are in known words, the page stays as it was read.
Small type on its side is read when it stands along the edge of a photograph, as the
photographer's name does. It is made larger first, and becomes a caption after the
caption of the picture. Nearly all of it has to be Hebrew letters, and three in ten in
known words. Other small type on its side is not read.

Three or more columns with a title over each, as on the contents page of a magazine (`reading/_titled.py`), are read one after the other:
a title, its rows, then the next column. The titles are headings, and the number under a column stays in the text, because it is the page
where the piece begins. A large first letter (`reading/_initials.py`) joins the word beside it. When nobody read it, it is
looked for on the scan and read in front of its row.
An opening quotation mark that stands low, „, is seen on the scan (`reading/_low_quotes.py`): the readers give it as a straight one or
leave it out. In wide prose with an uneven left edge,
a row much shorter than the two at each side of it ends a paragraph when it ends a sentence.

In old type a row with few words has wide spaces, and the readers can take it for two rows or more. On a page with two columns of prose set
to both margins, pieces that together fill their column are one row again. Such columns are not taken for a poem in two halves: their rows
have more letters than half a row of verse.

A page number on a dark or coloured disc is looked for inside the disc, in the
outer tenth of the page, and is read as black on white.

An isolated folio framed by rules is assigned its page-number role before
heading detection. When a full-width margin reading merges a running title and
a possible folio, the scan gap guides separate crop reads. A long connected
ornament stroke does not become a line of digits. On pointed pages, a failed
crop is retried with more room above and below for detached vowel marks and
with less ink from either side.

Regular rows of shallow, evenly spaced metre marks are detected above
larger letter shapes. Separate mark-only OCR boxes are dropped, and retry
crops omit the mark pixels. A verse row that shares a box with those marks
keeps its printed words and the part of the box that covers the letters.

A rule can establish the start of a small-type commentary block even when
the first OCR box overlaps the rule. Note continuation follows the same
column. This keeps the first lines of the commentary with its footnotes.
Small rows without a mark and without a rule over them, that begin well inside the right margin of the text
above, are no notes. They are the labels of a drawing, and stay text.

### Magazine pages

A page with photographs or drawings is read a second time where rows were joined over a picture or over the white between two
columns (`reading/_apart.py`). The pictures are found on the scan as dense areas with no rows in them, and are painted white before
missed lines are looked for. A joined row is cut at the edge of the picture or at the white strip, and its parts are read again as
crops; when they cannot be read, the row stays as it was. heocr can give the text at both sides of a picture as a table of two columns.
Without printed rules that is no table, and its rows go back to their columns.
Beside a quotation in large type the white strip is looked for in the rows over and under it. A small row that lies inside a row of
large type is dropped: it is the feet or the heads of its letters, read once more.
A photo of a page can have a shadow on it as dark as a picture. A picture has an edge, and into a shadow the paper darkens little by
little: what can be reached from the light paper without a step is paper.

`reading/_flow.py` puts the columns in order. Captions, labels of a drawing and quotations set upright stand after the text of their
column, not inside a sentence. Where several cuts divide the columns as well, the one in the clear of the white strip is taken, so that on a
tilted page a short last row does not reach over it and lose its column. In a column a new paragraph also begins at a black square (`■`, kept in the text), and after the end of a
sentence where bold print changes to regular or the row before stops short. `reading/_type.py` measures how thick the strokes are, the
colour, and the square. On a page with a picture, a few rows in another colour that are no heavier than the text are captions.

Prose set to both margins can begin its paragraphs at the margin, without an indent. On such a page, where hardly a row is inset alone, a
paragraph ends with a row that ends a sentence and had room left for the first word of the next one. A section number alone in its row
stands apart too. A page of dialogue has few full rows and could pass for a poem. It is prose when hardly a row stops early without the end of
a sentence, and it gets its paragraphs in the same way.

Notes at the end of an essay can have their numbers in the margin, outside the text. Four or more such numbers that count up each begin a
paragraph, also when a number was read as a row of its own. One number in between can be missing.

A page number close to the text, with no title beside it, counts when it stands alone at the outer corner or in the middle, or at the
right edge under a paragraph that has ended. The foot of a magazine's page (`reading/_foot.py`) has the number at the outer edge, a title
at the other, and often two short rows over the number, outside the text (גיליון 8, קיץ 1874). These are taken out of the rows they were
joined to, the number as the page number and the rest as running heads. The number and the title can also be read as two
lines. When the scan has white under the page, only the issue beside the text shows that such a row is the foot. A list with numbers at its
edge is left alone. Specks and pale marks of the other side above the text are dropped; three stars stay.
When only one of the two local readers knows a page number close to the text, the other one's sign in the same place, also a misread one, is the page number too.
A number at the right edge counts after a row that breaks off in a word with a hyphen, or when the pages beside it say that it is this page's number.

The print right under a picture is often small, slanted and coloured, and heocr can give scraps of it. When a piece of it has no words,
`reading/_under.py` finds its rows by their ink and reads each one whole. The scraps stay when that does not find more known words.

### Processors

n2 is loaded once and stays loaded while the app is open. It uses all processors but one, which stays for the ordinary reader. Set `HEOCR_PROOFREADER_CPU_THREADS=4` to measure what a computer with four processors does. The words don't depend on the number.
