"""Is there a newer Proofreader? Only when the person said yes (``Settings.updates``): one question to GitHub's list of
this app's releases, at most once a day. Nothing about the person or their books is sent; the answer is the release's
version. The app never downloads or installs anything by itself: the person opens the download page on our site, never
GitHub's page, which is made for programmers."""

from __future__ import annotations

import http.client
import json
import re
import ssl
import time
from datetime import date
from pathlib import Path
from typing import Callable

import truststore

from heocr_proofreader import __version__, net

HOST = "api.github.com"
PATH = "/repos/HeOCR/heocr-proofreader/releases?per_page=20"
DOWNLOAD_PAGE = "https://heocr.org/proofreader.html"
GUIDE = "https://heocr.org/proofreader-guide.html"  # in Hebrew, with pictures
EMAIL_SIGNUP = ""  # the mailing list's sign-up page, once there is one; until then the window says it is coming
DAY = 24 * 60 * 60
_STAGES = {"alpha": 0, "beta": 1, "rc": 2}


def version_key(tag: object) -> tuple[int, ...] | None:
    """``v0.1.0-beta.9`` → (0, 1, 0, 1, 9). A final release comes after all of its betas. Anything else: None."""
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?", tag) if isinstance(tag, str) else None
    if not found:
        return None
    major, minor, patch, stage, number = found.groups()
    return int(major), int(minor), int(patch), _STAGES[stage] if stage else 3, int(number or 0)


def newest(releases: object, current: str = __version__) -> dict | None:
    """The newest published release after ``current``: {"version", "url"}, or None."""
    mine = version_key(current)
    best = None
    for release in releases if isinstance(releases, list) else ():
        if not isinstance(release, dict) or release.get("draft") is not False:
            continue
        key = version_key(release.get("tag_name"))
        if key is None or mine is None or key <= mine or best and key <= best[0]:
            continue
        tag = release["tag_name"]
        best = key, {"version": tag.removeprefix("v"), "url": DOWNLOAD_PAGE}
    return best[1] if best else None


def fetch(timeout: float = 10) -> object:
    """GitHub's list of releases, or None without an answer."""
    connection = None
    try:
        with net.allowed(HOST):
            context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            connection = http.client.HTTPSConnection(HOST, 443, timeout=timeout, context=context)
            connection.request("GET", PATH, headers={"User-Agent": "HeOCR-Proofreader", "Accept": "application/vnd.github+json"})
            response = connection.getresponse()
            body = response.read(2_000_000)
            return json.loads(body) if response.status == 200 else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        if connection:
            connection.close()


def check(state_file: Path, current: str = __version__, now: Callable[[], float] = time.time,
          get: Callable[[], object] = fetch) -> dict | None:
    """A newer release, asking GitHub at most once a day; between questions, the last answer.

    A day is a day of the calendar. Counted as 24 hours, a version that came out in the evening was not told of the next morning,
    and somebody who opened the app a little earlier each day heard of it a day late."""
    try:
        state = json.loads(state_file.read_text("utf-8"))
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}
    checked = state.get("checked")
    if type(checked) in (int, float) and 0 <= now() - checked < DAY and date.fromtimestamp(checked) == date.fromtimestamp(now()):
        found = state.get("found")
        # Made again from the version alone: an answer an older app kept has GitHub's address in it.
        return newest([{"draft": False, "tag_name": "v" + str(found.get("version"))}], current) if isinstance(found, dict) else None
    releases = get()
    if releases is None:
        return None
    found = newest(releases, current)
    try:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"checked": now(), "found": found}), "utf-8")
    except OSError:
        pass
    return found
