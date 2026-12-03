# Local reading

The local reader keeps heocr's words unchanged and uses `repairs=False`. heocr documents that this disables its repair rules and preserves extracted text; on the made-up poem both settings returned the same printed text, so that fixture alone does not distinguish them. Disabling repairs avoids changes to punctuation and spelling on other pages.

Line kinds and paragraphs are inferred from position, size, indentation and spacing. Word boxes come from gaps in the scan when the number of gaps matches the text; otherwise they are estimates. These inferences can be wrong and the proofreader can correct the text and its structure.

The neural reader is offered first. It requires `models/n2.onnx` and its SHA-256 in `models/models.json`, or the development-only `HEOCR_PROOFREADER_DEV_N2` path. It reports `no_model` when unavailable or when the packaged digest does not match. Weights are not included in this repository. The ordinary reader chooses modern-documents, old-print, pointed or modern-literature according to the print setting.
