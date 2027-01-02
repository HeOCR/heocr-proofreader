# HeOCR Proofreader

**🌐 Website: [heocr.org](https://heocr.org)** · [HeOCR Proofreader page](https://heocr.org/proofreader.html)

For volunteers who proofread scanned Hebrew books and journals. It gives them a good first draft, and shows exactly where to look.

- **Opens** a PDF, a folder of images, a single image or a Word file with scans. A photographed spread becomes two pages.
- **Reads** on your computer with [heocr](https://github.com/HeOCR/heocr), without the internet. Gemini and Claude can read along, with your own key. You can also paste text you copied out of Gemini.
- **Compares** the readings word by word and marks the places where they differ. You choose or type; the scan shows the word you're on.
- **Keeps what is printed**, with its old spelling and its printing errors.
- **Saves** the whole book as Word.

For macOS 13 or later (Apple silicon and Intel) and Windows, free, Apache-2.0.

> **Beta.** Download the current Mac or Windows installer from [heocr.org](https://heocr.org/en/proofreader.html), or see [all releases](https://github.com/HeOCR/heocr-proofreader/releases).

## Run from a checkout

Use Python 3.12. From the repository root:

```sh
python scripts/prebuild_wheels.py
python -m pip install --find-links build/wheels ".[app]"
python scripts/get_models.py
```

Install Tesseract with Hebrew language data and set `HEOCR_PROOFREADER_DEV_TESSERACT`
to the absolute path of its executable. Then run `python -m heocr_proofreader`.
The model setup command needs internet access once. The local reader works offline
afterward. See [Local reading](docs/reading.md) for the print models and n2.

How it's built: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). For contributors and agents: [AGENTS.md](AGENTS.md).
