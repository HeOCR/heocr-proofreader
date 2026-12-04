"""Offline credits assembled from the same notices the app ships."""

from __future__ import annotations

import json
import re
import sys
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit

from heocr_proofreader import __version__

UI = Path(__file__).resolve().parent / "ui"
RESOURCES = UI.parent.parent / "resources"
CHECKOUT = UI.parents[3]
PROJECT = "https://github.com/HeOCR/heocr-proofreader"
URL = re.compile(r"https://[^\s<>\])]+")
AUDIT = "THIRD_PARTY_LICENSES.md"
LICENCES = {
    "Apache-2.0", "OFL-1.1", "CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "Unicode-3.0",
    "BSD-2-Clause", "BSD-3-Clause", "MIT", "PSF-2.0", "0BSD", "zlib", "FTL", "PD",
}
# Version strings from the name tables of the packaged WOFF2 subsets.
FONTS = {
    "Frank Ruhl Libre": ("frank-ruhl-libre", "crFrank", "6.004"),
    "Noto Serif Hebrew": ("noto-serif-hebrew", "crSerif", "2.004"),
    "Noto Sans Hebrew": ("noto-sans-hebrew", "crSans", "3.001"),
    "JetBrains Mono": ("jetbrains-mono", "crMono", "2.211"),
}
READER_USE = {
    "modern": "crModern", "literature": "crLiterature", "oldprint": "crOld",
    "pointed": "crPointed", "n2": "crN2",
}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def _project_document(resources: Path, name: str) -> str:
    paths = [resources / name]
    if (CHECKOUT / "pyproject.toml").is_file():
        paths.append(CHECKOUT / name)
    for path in paths:
        if text := _read(path):
            return text
    try:
        package = metadata.distribution("heocr-proofreader")
    except metadata.PackageNotFoundError:
        return ""
    for file in package.files or ():
        if file.name == name and "licenses" in file.parts:
            return _read(package.locate_file(file))
    return ""


def _pins(resources: Path) -> dict:
    try:
        return json.loads(_read(resources / "models" / "models.json"))
    except ValueError:
        return {}


def _row(name: str, note: str = "", *, licence: str = "", url: str = "",
         detail: str = "", version: str = "", document: str = "") -> dict:
    return {"name": name, "note": note, "licence": licence, "url": url, "detail": detail,
            "version": version, "document": document}


def _audit_rows(audit: str) -> list[dict]:
    def plain(text: str) -> str:
        return re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", text.replace("`", ""))

    rows = []
    for line in audit.splitlines():
        if not line.startswith("|"):
            continue
        fields = [plain(cell.strip()) for cell in line[1:-1].split("|")]
        if len(fields) < 3 or fields[0] in {"Component", "Font"} or set(fields[0]) <= {"-", ":"}:
            continue
        if fields[1] in {"400, 500, 700", "500, 700"} or fields[0].startswith("HeOCR "):
            continue
        if len(fields) == 3:
            name, licence, detail = fields
            version = ""
        else:
            name, version, licence, detail = fields[:4]
        if (sys.platform != "win32" and detail.startswith("Windows")
                or sys.platform != "darwin" and detail.startswith("macOS")):
            continue
        rows.append(_row(name, "crTesseract" if name == "Tesseract OCR" else "",
                         licence=licence if licence in LICENCES else "", version=version,
                         detail="" if licence in LICENCES else licence,
                         url="https://github.com/tesseract-ocr/tesseract" if name == "Tesseract OCR" else ""))
    return rows


def _training_sources(notices: str, credits: str) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {group: [] for group in ("books", "papers", "pointed", "made", "donated")}
    urls = dict.fromkeys(url.rstrip(".,;") for url in URL.findall(notices))
    sources = (
        ("books", "Project Ben-Yehuda", "crBenYehuda", "PD", "benyehuda.org"),
        ("books", "HeOCR Hebrew Print Line Pairs", "crLinePairs", "CC-BY-SA-4.0", "HeOCR/hebrew-print-line-pairs"),
        ("books", "Tesseract language data", "crLangdata", "Apache-2.0", "tesseract-ocr/langdata_lstm"),
        ("pointed", "Rivok v2 line pairs", "crRivok", "CC-BY-SA-4.0", "datasets/Rivok/tesseract-heb-rivok-v2-lines"),
        ("pointed", "Miqra according to the Masorah", "crWikisource", "CC-BY-SA-4.0", "Miqra_according_to_the_Masorah"),
        ("pointed", "Hebrew Wikisource", "crWikisource", "CC-BY-SA-4.0", "he.wikisource.org"),
        ("made", "HeOCR phone captures", "crPhone", "CC0-1.0", "HeOCR/trn-phpack1-phone-captures"),
    )
    for group, name, note, licence, marker in sources:
        if url := next((url for url in urls if marker in url), ""):
            groups[group].append(_row(name, note, licence=licence, url=url))
    for group, key, marker, licence in (
        ("pointed", "crMishnah", "Mishnah (Torat Emet, public domain)", "PD"),
        ("pointed", "crWikipedia", "Hebrew Wikipedia (CC BY-SA 4.0", "CC-BY-SA-4.0"),
        ("papers", "crGazettes", "Knesset and from official gazettes", "PD"),
        ("made", "crSynthetic", "lines drawn by HeOCR's generators", ""),
        ("made", "crSheets", "HeOCR's own printed sheets", "CC0-1.0"),
    ):
        if marker in notices:
            groups[group].append(_row("", key, licence=licence))

    section = ""
    for line in credits.splitlines():
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")):
            section = line
            if section.startswith("Territory names") and (url := URL.search(section)):
                groups["made"].append(_row("Unicode CLDR", "crCLDR", licence="Unicode-3.0",
                                           detail=section[:url.start()].rstrip(), url=url[0].rstrip(".")))
            continue
        if "CC BY 4.0" not in section or not (url := URL.search(line)):
            continue
        title = line[:url.start()].strip().rstrip(",")
        url = url[0].rstrip(".,;")
        if section.startswith("Hebrew Wikinews"):
            groups["papers"].append(_row("", "crWikinews", licence="CC-BY-4.0", detail=url, url=url))
        else:
            group = "papers" if section.startswith("Articles") else "made"
            groups[group].append(_row(title or url, licence="CC-BY-4.0", url=url))
    return groups


def catalog(resources: Path = RESOURCES, ui: Path = UI) -> tuple[dict, tuple[str, ...]]:
    """Return credit rows and opaque link targets derived only from app files."""
    files = resources / "licenses"
    pins = _pins(resources)
    models = dict(pins.get("files", {}))
    if pins.get("n2"):
        models["n2"] = pins["n2"]
    readers = []
    documents: dict[str, dict[str, dict]] = {}
    for key, model in models.items():
        if key not in READER_USE:
            continue
        notice = _read(files / f"heocr-model-{key}-NOTICE.txt")
        if not notice:
            continue
        name = model.get("name", "HeOCR n2")
        version = model.get("revision", "")[:7] if key == "n2" else ""
        if key == "n2":
            repository = model.get("repo", "")
            url = f"https://huggingface.co/{repository}/tree/{model['revision']}" if repository and version else ""
        else:
            url = f"https://doi.org/{model['doi']}" if model.get("doi") else ""
        licence = model.get("licence", "")
        readers.append(_row(name, READER_USE[key], licence=licence, version=version, url=url, document=notice))
        path = files / f"heocr-model-{key}-LICENSE.txt"
        if licence and (text := _read(path)):
            documents.setdefault(licence, {})[name] = {"file": f"resources/licenses/{path.name}", "text": text}

    fonts = []
    font_licences = {}
    for name, (stem, key, version) in FONTS.items():
        path = ui / "fonts" / f"OFL-{stem}.txt"
        if text := _read(path):
            copyright = text.split("\n", 1)[0]
            url = URL.search(copyright)
            detail = copyright[:url.start()].rstrip(" (") if url else copyright
            fonts.append(_row(name, key, licence="OFL-1.1", detail=detail, version=version,
                              url=url[0] if url else ""))
            font_licences[name] = {"file": f"window/ui/fonts/{path.name}", "text": text}

    audit = _project_document(resources, AUDIT)
    app = _row("HeOCR Proofreader", "crAppLinks", licence="Apache-2.0", url=PROJECT,
               document=_project_document(resources, "NOTICE"))
    software = _audit_rows(audit)
    training = _read(files / "heocr-model-n2-CREDITS.txt")
    groups = _training_sources("\n".join(row["document"] for row in readers), training)
    documents["OFL-1.1"] = font_licences
    if license_text := _project_document(resources, "LICENSE"):
        apache = documents.setdefault("Apache-2.0", {})
        documents["Apache-2.0"] = {"HeOCR Proofreader": {"file": "LICENSE", "text": license_text}, **apache}
    for row in software:
        stem = {"Tesseract OCR": "tesseract", "Leptonica": "leptonica", "OpenJPEG": "openjpeg"}.get(
            row["name"], row["name"])
        path = files / f"{stem}-LICENSE.txt"
        if re.fullmatch(r"[\w.-]+", stem) and (text := _read(path)):
            row["document"] = text
    links: list[str] = []
    for row in [app, *readers, *fonts, *software, *(row for rows in groups.values() for row in rows)]:
        url = row.pop("url")
        if url:
            try:
                target = urlsplit(url)
            except ValueError:
                continue
            if target.scheme == "https" and target.hostname and not target.username and not target.password:
                row.update(link=len(links), host=target.hostname)
                links.append(url)
    return {"version": __version__, "app": app, "readers": readers, "fonts": fonts, "software": software,
            "texts": groups, "documents": documents, "audit": audit, "training": training}, tuple(links)
