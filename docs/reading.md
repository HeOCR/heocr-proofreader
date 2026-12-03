# Local reading

The local reader keeps heocr's words unchanged and uses `repairs=False`. heocr documents that this disables its repair rules and preserves extracted text; on the made-up poem both settings returned the same printed text, so that fixture alone does not distinguish them. Disabling repairs avoids changes to punctuation and spelling on other pages.

Line kinds and paragraphs are inferred from position, size, indentation and spacing. A short margin line is a running head when a large gap separates it from the other lines or a similar line has already appeared on another page in the open book. Headings get first consideration. A page number must stand on its own, and a footnote must start with a printed mark in smaller type set apart from the body. Uncertain lines stay in the text. Word boxes come from gaps in the scan when the number of gaps matches the text; otherwise they are estimates. These inferences can be wrong and the proofreader can correct the text and its structure.

Run `python scripts/get_models.py` from a checkout to install the four pinned
print models. The ordinary reader chooses modern-documents, old-print, pointed
or modern-literature according to the print setting. If the requested model
cannot be used, it tries the other print models and then stock Hebrew Tesseract.
The reader panel reports a fallback and the saved reading records the model used.

The installer also checks for a public n2 pin. It reports that n2 is awaiting
release while its address and SHA-256 are empty. Once the public pin is added,
run the same command to install `models/n2.onnx` and its manifest. For a trial
with authorized local weights, set `HEOCR_PROOFREADER_DEV_N2` to the absolute
path to the weights. The reader checks the digest again if the weights or
manifest change.

For trials before the next heocr release, install the branch from
[heocr #339](https://github.com/HeOCR/heocr/pull/339) in the app's environment
after installing the checkout dependencies:

```sh
python -m pip install --force-reinstall --no-deps "heocr @ git+https://github.com/HeOCR/heocr.git@codex/remove-python-bidi"
```

This branch provides heocr's own bidirectional code for n2. The proofreader
reports `no_model` while the weights or this runtime are unavailable.

When installed heocr supports `crnn_word_confidence` ([heocr #349](https://github.com/HeOCR/heocr/pull/349)),
the n2 adapter requests it and attaches scores to matching word offsets after
layout has set their boxes. The word and letter probabilities are saved on a
0–1 scale. Letter margins retain the upstream 0–100 scale. A recognized word
with no confidence leaves those fields empty. The heocr 0.4.x extraction path
works with or without the optional argument.
