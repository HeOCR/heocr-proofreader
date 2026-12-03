# Agent instructions

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) first: the parts, who owns which files, and what they promise each other.

## Setup and tests
- Python 3.12: `python scripts/prebuild_wheels.py && pip install --find-links build/wheels -e ".[test,app]"`, then `python -m pytest`. No Tesseract, key or network is needed.
- The app from a checkout: `python -m heocr_proofreader`. To read with heocr, set `HEOCR_PROOFREADER_DEV_TESSERACT` to a Tesseract with Hebrew data, or run the **Tesseract** workflow and `scripts/assemble_resources.py --models`.

## Branches and pull requests
- Branch from the latest `main` as `<tool>/<topic>`; Conventional Commits; small PRs.
- A PR body starts with `Agent: <role>[<tool>#<host>] | Thread: <thread> @ heocr-proofreader`.
- A part's PR changes only that part's files. What it needs elsewhere, it lists under "Needs from the architect".
- Don't merge your own PR. It needs green CI and a review.

## Hard boundaries
- **Faithful to the print.** Nothing corrects spelling, punctuation or niqqud, and no prompt asks a service to.
- **The proofreader's words are safe.** A token with `by="user"` is never changed except by the proofreader.
- **Network** only inside `net.allowed(...)`, only for the two services and the donation. No update check, analytics, crash reports or remote fonts.
- **Keys** only in the system's keychain: never in a file, a log, an error message, an exception's text or a test.
- **Donation** only with `consent == "yes"` (the person's own click) and `public_domain == "yes"`, only after "page done", without a name or an e-mail address.
- **Dependencies** are the architect's. Use what `pyproject.toml` has. Only permissive licences; no copyleft.
- **Test text is invented.** No real scans, texts, names of people or projects, machine paths or credentials in the repository.
- Windows matters as much as macOS: `pathlib`, UTF-8 named in every `open`, no file open while it's replaced.
