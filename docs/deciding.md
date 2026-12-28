# Deciding

The deciding package uses Python’s standard library and reads only its bundled vocabulary at runtime. It anchors matching words across the page and aligns changed spans in a narrow band, allowing a one-to-two-word match, and uses heocr's line structure and places when available. Missing places are estimated from nearby boxes. Choices retain the actual reader forms, including printing errors; similar-looking quotation marks and hyphens compare alike. A split reading may occupy one token containing two words.

For letters, each family gets one vote. The two heocr readers are represented by their higher-weight reader. When pasted Gemini and API Gemini disagree, the other families choose and the place is marked. When only Gemini and heocr vote, the family with the higher letter weight for the print kind supplies the displayed reading. Old print (including pre-1950 literature) starts with a higher weight for heocr-n2. Modern and unknown print start with a higher weight for Gemini. Learning can change the lead. With two independent votes within five percentage points, a known Hebrew word can replace a vocabulary miss. This rule leaves missing words, unusual signs, family majorities, and paste conflicts to the usual voting rules. Any disagreement between the two families is marked. A disagreement found only among a family's other readings gets a soft mark and does not affect the vote. For three families the sum of the reader confidence odds selects the letters; a majority is marked soft even when a higher weight changes the selection. Pointing is compared separately, and an actual pointed reading with matching letters can be selected. The initial confidence estimates are deliberately provisional; twenty prior observations smooth learned counts for each print type. `learn` records only disputed places and keeps letter and point counts separate.

When a new answer arrives, alignment maps existing places to the new draft, retaining user tokens, their IDs and notes. Matched lines keep their IDs and the proofreader's paragraph overrides. A line keeps its earlier kind and footnote marker only if the proofreader set its kind. Paragraph numbers are then recomputed from the new reading and the overrides. Line replacement keeps unchanged tokens, gives inserted words new IDs and estimates their boxes.

Pasted-book matching indexes page words and searches likely page locations in order. Unmatched material is returned as `left` and weak or missing matches are `unsure`. It is a heuristic: highly repetitive pages, moved footnotes and insertions inside a matched span can require manual review.

On a two-column page, unboxed lines with unique textual matches are put
into the boxed order before word alignment. The matches can distinguish
two portions of a local line that crosses the gutter. Repeated text from
an unboxed answer uses a single matching boxed row once. Text that matches
two distinct printed places keeps both.

With a single reader family, unexpected letters or mixed digits, a bare Hebrew letter, and a final letter in the middle of a word are strong marks. A vocabulary miss is a soft mark. The vocabulary covers Hebrew prefixes and ignores vowel points when checking membership. Hebrew abbreviations written with geresh or gershayim are exempt from vocabulary checks. The shown text always stays as read. See the [vocabulary licence and build recipe](../src/heocr_proofreader/deciding/LEXICON-LICENSE.md).

Latin letters count as unexpected in a Hebrew row, but not in a quotation. In a row with three English words of the bundled list (`deciding/_english.py`, one of them longer than three letters), and in the rows next to it, the words of the list, their regular forms and common first names get no mark. A misread word or a surname in the quotation keeps its strong mark.

When a reader supplies letter scores, the weakest is used. A reader can supply the weakest letter at word level through `Word.sure` or at line level through `Line.sure`. The line value is a fallback for missing word scores. Below 0.80 is strong and below 0.85 is soft. The current heocr document API does not expose these scores to the app. Missing scores leave the sign and vocabulary checks available.

The window receives `reader_family_count` on `page_view` and on each `book_view.pages` item. A count of one means the draft has no independent comparison, even if it has zero marks. A count of zero means there is no usable draft. The existing strong and soft counts still count places to review.

For a page with n2 as its only reader, words with a letter margin use the
n2 review queue. The score is the lowest letter margin, minus 10 for an unknown
word. Within each page the lowest 6% of scored words are marked, rounded down,
with reading order breaking ties. Unscored words keep the ordinary checks.
Before the vote, slanted quotation marks that a local reader gives as two marks (`'"`) become one (`deciding/_quotes.py`): where the other
reader has one mark in the same word, and, on a page with three such words, also where it has less than that. A row with one quotation inside
another is left alone.

Obvious sign faults get strong marks outside the confidence budget.
An alternative from n2 can be offered as a suggestion with no vote and does not
influence the draft or the learned weights.

When both local engines return text, their disagreements are marks even when n2
supplies the shown word. Agreeing local words do not get single-reader doubt
marks. The local engines still share one family vote.

In pointed print the letters and niqqud use separate scores. The draft keeps
the letter winner's text and punctuation and votes on vowels, dagesh, shin
dots, and other points separately at each letter. A holam moving between a
letter and the adjacent vav is voted as one placement. Voters must have read
the same letters and supplied some pointing. API and pasted Gemini share a
voice. Both local readers can vote on points.

The mark priors come from 34 checked development pages from 12 books. They
use accuracy on disputed sites, with rates for each mark and letter-agreement
context smoothed toward the reader's overall rate. Claude starts at the mean
of the three measured production readers. The book's learned point counts
are applied as before, with twenty prior observations. The word-level
pointing is the fallback when there is no mark decision, including ties.
A bare letter winner can take compatible pointing when there is only one
pointed form. Canonical comparison ignores invisible direction controls.
Choices retain the readers' original forms, and a combined form is shown
without attributing it to a reader.

An observed superscript reference can stay with its word when the same
number appears as a printed footnote marker on the page. The word and its
pointing must match the shown form. The original choices remain available.

In pointed text a spaced punctuation sign can take the form read with the
boxed word. The spelling, points and punctuation must agree before changing
the attachment. A dash or other separately read sign keeps its own place.

When Gemini or pasted Gemini supplies a whole unmatched line, its matched
neighbours in that reading determine where it goes. A folio or running head is
reserved for its own text. A recovered line can use an unread scan box or join
fragments backed by the same local line. If the proofreader already typed the
line, a later reading keeps that line and its text. Ambiguous boxes still need
review.
If exactly one unread box sits between two matched lines, it receives the
intervening words even when all three are in one cloud paragraph.

Local folio and running-head boxes reserve their own places in the draft.
An unlocated transcription can support a folio when a standalone margin
line agrees with a local value or visibly frames the number with dashes.
The two reader families can corroborate the same number while retaining
their original transcriptions as choices. The body aligns separately.

A local reader can return the right halves of several verse rows before
their left halves. When a boxed peer reads the two fragments as one line
on multiple rows, the draft puts those body fragments in scan order before
aligning words. Separate columns without that evidence keep their reader order.
An unboxed verse reading can also establish the pairing when each of two
or more scan rows matches a whole reader line, including both halves.
This can reunite halves that the local reading separated with a footnote.
When a vote would leave a measured word empty, the draft keeps the word
from that box and marks it softly. A genuinely unread line still needs review.

When the two local readers put the same rows in a different order, the second
reader's rows are matched to the draft's rows by their place on the scan and
follow the draft's order before words are aligned. A row with no match stays
behind the row it followed. The draft keeps the order of its own reader.

With only the two local readers, a measured row supplied by the peer can
be displayed for review between two neighbouring rows they both read.
A narrow inline label or note-reference fragment belongs to the adjacent
row. It keeps a soft place for review, with its text when a peer supplies
the same measured box. A separate unread line still requires a decision.
Scan preprocessing identifies metre-only boxes before they enter the
reading. A saved empty box has no ink classification until rereading.

## Reviewing marks

The draft retains main's marks and strengths. Metre signs and ornaments
retain their printed forms and carry no word mark. Causes are kept as
review data.

`page_view.review_groups` lists the token IDs for each strong or soft review
action. It groups repeated alternatives and puts the page's niqqud differences
in one soft group. The individual token marks stay available while the
proofreader inspects the groups. The book counter and next-place navigation
use the groups.

`edit(page, {"do": "confirm_rest"})` accepts the soft places in one undo step.
With `"kind": "points"` it accepts only the niqqud differences. Confirmation
leaves strong marks available for individual review.

Choosing or confirming an exact set of nonempty alternatives answers the same
disagreement elsewhere in the book. Unfinished pages show the chosen form and
its source page in `review_source`, with the original choices still available.
A local exception can use `"scope": "word"`. `forget_repeat` on a source
page's token drops its remembered answer. Undo restores the source page and
its previous repeat choices.

## Measuring review costs

`scripts/count_review_marks.py` reads saved drafts' inputs and writes aggregate
and per-page counts as JSON. It requires no reader or service call. Run it
against the same saved readings for each revision.

```sh
PYTHONPATH=src python scripts/count_review_marks.py --trial PATH_TO_BOOKS --references PATH_TO_REFERENCES --probes PATH_TO_PROBES
```

Full reference JSON maps a book folder stem and page ID to a list of checked
lines. Optional line probes map the same IDs to `band` (top and bottom scan
fractions) and `words`, with `skip_ordinal` for a verse line number. The
script compares the probes by letters and the complete pages by letters and
printed form. Omitted text with no token is included in the unmarked error
count. The made-up fixture runs alongside the trial by default.

Use `--validate` to report the actions and errors left after the strong-only
and all-marked passes. The strong-only count includes the action to confirm
the rest. A repeat counts as one action only when its checked members have
the same available correct choice. Use `--no-repeat-credit` for the main
baseline.
