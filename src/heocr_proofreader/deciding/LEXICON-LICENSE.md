# Hebrew vocabulary

`hebrew_words.txt.gz` is released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).
It is a frequency-selected list of distinct words, without sentence order, from the CC0
[HeOCR htext pby-v3.2 plain corpus](https://huggingface.co/datasets/HeOCR/htext-pby/tree/aa1039d3b6d7f791c153c743458f02624bf2369a).
The upstream release credits Project Ben-Yehuda, its transcribers and proofreaders, and
the authors and translators of the original public-domain literature.

Download `data/pby_lines_il_plain_v3.txt` at the linked revision, then run
`python src/heocr_proofreader/deciding/build_lexicon.py /path/to/pby_lines_il_plain_v3.txt`.
The script checks the source SHA-256 and caps the vocabulary at 2,950,000 uncompressed bytes.
The vocabulary offers evidence for review. A word absent from it may still be printed correctly.

# English vocabulary

`english_words.txt.gz` holds the lower-case words of `web2` and the first names of `propernames`, the lists that come with BSD systems and
macOS. The words are the headwords of Webster's New International Dictionary, Second Edition (1934), whose copyright has lapsed according
to the lists' own README. Rebuild it with `python src/heocr_proofreader/deciding/build_english.py /usr/share/dict`.
It only tells which English words in a quotation need no mark for review. It never changes a word.
