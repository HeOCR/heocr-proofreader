# Deciding

The deciding package uses Python’s standard library and reads only its bundled vocabulary at runtime. It anchors matching words across the page and aligns changed spans in a narrow band, allowing a one-to-two-word match, and uses heocr's line structure and places when available. Missing places are estimated from nearby boxes. Choices retain the actual reader forms, including printing errors; similar-looking quotation marks and hyphens compare alike. A split reading may occupy one token containing two words.

Each family gets one vote. The two heocr readers are represented by their higher-weight reader. When pasted Gemini and API Gemini disagree, the other families choose. When only Gemini and heocr vote, the family with the higher letter weight for the print kind supplies the displayed reading. Old print (including pre-1950 literature) starts with a higher weight for heocr-n2. Modern and unknown print start with a higher weight for Gemini. Learning can change the lead. With two independent votes within five percentage points, a known Hebrew word can replace a vocabulary miss. This rule leaves missing words, unusual signs, family majorities, and paste conflicts to the usual voting rules. Disagreements within a family also supply review evidence. For three families the sum of the reader confidence odds selects the letters. Pointing is compared separately, and an actual pointed reading with matching letters can be selected. The initial confidence estimates are deliberately provisional; twenty prior observations smooth learned counts for each print type. `learn` records only disputed places and keeps letter and point counts separate.

When a new answer arrives, alignment maps existing places to the new draft, retaining user tokens, their IDs and notes. Matched lines keep their IDs and the proofreader's paragraph overrides. A line keeps its earlier kind and footnote marker only if the proofreader set its kind. Paragraph numbers are then recomputed from the new reading and the overrides. Line replacement keeps unchanged tokens, gives inserted words new IDs and estimates their boxes.

Pasted-book matching indexes page words and searches likely page locations in order. Unmatched material is returned as `left` and weak or missing matches are `unsure`. It is a heuristic: highly repetitive pages, moved footnotes and insertions inside a matched span can require manual review.


With a single reader family, unexpected letters or mixed digits, a bare Hebrew letter, a final letter in the middle of a word, and a vocabulary miss supply review evidence. The vocabulary covers Hebrew prefixes and ignores vowel points when checking membership. Hebrew abbreviations written with geresh or gershayim are exempt from vocabulary checks. The shown text always stays as read. See the [vocabulary licence and build recipe](../src/heocr_proofreader/deciding/LEXICON-LICENSE.md).

When a reader supplies letter scores, the weakest is used. A reader can supply the weakest letter at word level through `Word.sure` or at line level through `Line.sure`. The line value is a fallback for missing word scores. Confidence below 0.85 supplies review evidence. Missing scores leave the sign and vocabulary checks available.

The window receives `reader_family_count` on `page_view` and on each `book_view.pages` item. A count of one means the draft has no independent comparison, even if it has zero marks. A count of zero means there is no usable draft. The existing strong and soft counts still count places to review.

With n2 as the only reader, measured letter margins supply review evidence
for each word. The smallest margin is used. The word's margin and vocabulary
class determine its rate without a page quota. An alternative from n2 can
be offered as a suggestion with no vote.

When both local engines return text, their disagreements supply evidence even when n2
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

## Reviewing marks

Review strength follows the rate of wrong displayed forms for the closest
kind with at least 15 checked places. The lookup uses print kind, agreement
among readers and the evidence for that disagreement before backing off to
broader kinds. Omission evidence includes the readers without a word, nearby
shifted readings, short note signs and boxed ink. Letter differences also use
the substituted pair, vocabulary evidence and n2's margin when available.
Rates of at least one in four are strong, rates from one in fifteen are soft,
and lower rates leave the place unmarked.

Niqqud-only differences stay soft. Metre signs and ornaments retain their
printed forms and carry no word mark. Whole unread scan lines remain strong
because they are requests to transcribe a region.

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

Use `--validate` to leave each book out of the fit and count the actions and
errors left after the strong-only and all-marked passes. The strong-only
count includes one action to confirm the rest when soft places remain.
The simulation counts a repeat as one action only when its checked members
have the same available correct choice. `--development` adds JSON line cases
with a book, page, reference words and saved text by reader. `--fit-rates`
exports the supported aggregate counts for the application.
