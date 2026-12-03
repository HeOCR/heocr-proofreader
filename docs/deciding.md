# Deciding

The deciding package uses Python’s standard library and reads only its bundled vocabulary at runtime. It anchors matching words across the page and aligns changed spans in a narrow band, allowing a one-to-two-word match, and uses heocr's line structure and places when available. Missing places are estimated from nearby boxes. Choices retain the actual reader forms, including printing errors; similar-looking quotation marks and hyphens compare alike. A split reading may occupy one token containing two words.

Each family gets one vote. The two heocr readers are represented by their higher-weight reader. When pasted Gemini and API Gemini disagree, the other families choose and the place is marked. When only Gemini and heocr vote, the family with the higher letter weight for the print kind supplies the displayed reading. Old print (including pre-1950 literature) starts with a higher weight for heocr-n2. Modern and unknown print start with a higher weight for Gemini. Learning can change the lead. With two independent votes within five percentage points, a known Hebrew word can replace a vocabulary miss. This rule leaves missing words, unusual signs, family majorities, and paste conflicts to the usual voting rules. Any disagreement between the two families is marked. A disagreement found only among a family's other readings gets a soft mark and does not affect the vote. For three families the sum of the reader confidence odds selects the letters; a majority is marked soft even when a higher weight changes the selection. Pointing is compared separately, and an actual pointed reading with matching letters can be selected. The initial confidence estimates are deliberately provisional; twenty prior observations smooth learned counts for each print type. `learn` records only disputed places and keeps letter and point counts separate.

When a new answer arrives, alignment maps existing places to the new draft, retaining user tokens, their IDs and notes. Matched lines keep their IDs and the proofreader's paragraph overrides. A line keeps its earlier kind and footnote marker only if the proofreader set its kind. Paragraph numbers are then recomputed from the new reading and the overrides. Line replacement keeps unchanged tokens, gives inserted words new IDs and estimates their boxes.

Pasted-book matching indexes page words and searches likely page locations in order. Unmatched material is returned as `left` and weak or missing matches are `unsure`. It is a heuristic: highly repetitive pages, moved footnotes and insertions inside a matched span can require manual review.


With a single reader family, unexpected letters or mixed digits, a bare Hebrew letter, and a final letter in the middle of a word are strong marks. A vocabulary miss is a soft mark. The vocabulary covers Hebrew prefixes and ignores vowel points when checking membership. Hebrew abbreviations written with geresh or gershayim are exempt from vocabulary checks. The shown text always stays as read. See the [vocabulary licence and build recipe](../src/heocr_proofreader/deciding/LEXICON-LICENSE.md).

When a reader supplies letter scores, the weakest is used. A reader can supply the weakest letter at word level through `Word.sure` or at line level through `Line.sure`. The line value is a fallback for missing word scores. Below 0.80 is strong and below 0.85 is soft. The current heocr document API does not expose these scores to the app. Missing scores leave the sign and vocabulary checks available.

The window receives `reader_family_count` on `page_view` and on each `book_view.pages` item. A count of one means the draft has no independent comparison, even if it has zero marks. A count of zero means there is no usable draft. The existing strong and soft counts still count places to review.

For a page with n2 as its only reader, words with a letter margin use the
n2 review queue. The score is the lowest letter margin, minus 10 for an unknown
word. Within each page the lowest 6% of scored words are marked, rounded down,
with reading order breaking ties. Unscored words keep the ordinary checks.
Obvious sign faults get strong marks outside the confidence budget.
An alternative from n2 can be offered as a suggestion with no vote and does not
influence the draft or the learned weights.

When both local engines return text, their disagreements are marks even when n2
supplies the shown word. Agreeing local words do not get single-reader doubt
marks. The local engines still share one family vote.

In pointed print the letters and niqqud use separate scores. The starting
weights come from disagreements on 30 development pages from ten scan items
absent from n2's training list. Point accuracy uses only readers with the
correct letters when their pointing differs. Each rate adds two correct and
two incorrect observations to smooth it toward 0.5. Pasted Gemini starts with
Gemini's rates. Readers outside the comparison start at the pooled rates.
Voting and learning use
Unicode canonical order for points and ignore invisible direction controls.
Meteg and the two holam forms keep their distinctions. The point weights choose
a reader independently, including both local readers. The draft keeps the
letter winner's letters and punctuation. When the two winners agree on the
letters, the draft copies the marks onto those letters. A bare reading never
supplies points. A bare letter winner takes the highest-weight pointing
available for its letters. A pointed letter winner keeps its own points
when the point winner read different letters. Choices retain the readers'
original texts.
A tie keeps the letter winner's form. Proofread pages can teach different
weights.

## Experimental crop review

`deciding.crop_review` defaults to `off`. Select `local` or `gemini`
to prepare a separate pass over marked draft words. The pass uses measured
word boxes, ink found inside estimated boxes, or an RTL gap bounded by
measured neighbours. A crop retains nearby print and identifies the target
rectangle. The request sends the crop and a label, with no reader alternatives.

The answer can confirm the displayed print, select another existing reader
form as soft, or leave the place strong if it is uncertain or new to the
readers. An explicitly empty frame can corroborate a reader's omission.
Pointed books use the same niqqud normalization as voting. The default keeps
confirmed places soft. Applying answers preserves user tokens and their IDs.
Pass the immutable `ReviewPlan` back when applying asynchronous answers. Its
revision check discards answers if a later reading or edit changed the draft.

`scripts/measure_crop_review.py` runs the pilot, inventory, local and
Gemini passes, and leave-one-book-out report. Supply public-domain scans and
references outside the repository. The trial inputs are the saved book
readings, an independently checked reference by page, and the development
panel's verified line boxes and saved reading windows. The local pass runs
the measured heocr model and n2 at two scales with extra margin. It runs o1
as a third engine for old print. Agreement across scales gives an engine
one vote. The Gemini pass groups cropped places in a request and reserves
the maximum charge before sending. Paid runs require `--public-domain`
and an explicit key file. The script reuses completed batches. The report
uses the action and error scorer from the review-group change.
Session and settings integration requires the architect's handoff.

## Placing recovered text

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
