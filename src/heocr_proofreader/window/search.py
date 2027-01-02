"""Find text in the book's available transcriptions."""

from bisect import bisect_right
from collections.abc import Callable
from unicodedata import category, normalize
from heocr_proofreader.editing import line_matches


def _fold(text: str) -> str:
    letters = (letter for letter in normalize("NFD", text.casefold())
               if not ("\u0590" <= letter <= "\u05ff" and category(letter) == "Mn"))
    return " ".join("".join(letters).split())


class BookSearch:
    def __init__(self) -> None:
        self._pages: dict[str, list[tuple[str, list[str], list[int], list[str]]]] = {}

    def invalidate(self, page: str) -> None:
        self._pages.pop(page, None)

    def missing(self, pages: tuple[str, ...]) -> list[str]:
        """The pages a search still has to read."""
        return [page for page in pages if page not in self._pages]

    def add(self, page: str, page_view: Callable[[str], dict]) -> None:
        if page not in self._pages:
            self._pages[page] = self._index(page_view(page))

    def _index(self, view: dict) -> list[tuple[str, list[str], list[int], list[str]]]:
        lines = []
        for line in (view["text"] or {}).get("lines", []):
            words, originals, starts, ids = [], [], [], []
            offset = 0
            for token in line["tokens"]:
                word = _fold(token["text"])
                if word:
                    words.append(word)
                    originals.append(token["text"])
                    starts.append(offset)
                    ids.append(token["id"])
                    offset += len(word) + 1
            if words:
                lines.append((" ".join(words), originals, starts, ids))
        return lines

    def next_word(self, query: str, pages: tuple[str, ...], page_view: Callable[[str], dict],
                  page: str, token: str) -> dict:
        """Continue after the last word visited, even when correcting it removed a hit."""
        if page not in pages:
            return {"error": "no_such_place"}
        for at in pages[pages.index(page):]:
            self.add(at, page_view)
            for _, originals, _, ids in self._pages[at]:
                if token:
                    if token not in ids:
                        continue
                    start = ids.index(token) + 1
                    token = ""
                else:
                    start = 0
                for i, _, _, _ in line_matches(originals, query):
                    if i >= start:
                        return {"page": at, "token": ids[i]}
            if token:  # the line disappeared, so there is no safe starting place
                return {"error": "no_such_place"}
        return {}

    def find(self, query: str, pages: tuple[str, ...], page_view: Callable[[str], dict], *,
             whole_words: bool = False, offset: int = 0) -> dict:
        term = _fold(query)
        matches, total, available = [], 0, 0
        if term:
            for page in pages:
                self.add(page, page_view)
                available += bool(self._pages[page])
                for folded, originals, starts, ids in self._pages[page]:
                    text = " ".join(originals)
                    if whole_words:
                        occurrences = {}
                        for i, _, _, _ in line_matches(originals, query):
                            occurrence = occurrences.get(i, 0)
                            occurrences[i] = occurrence + 1
                            if total >= offset and len(matches) < 50:
                                matches.append({"page": page, "token": ids[i], "line": text, "occurrence": occurrence})
                            total += 1
                        continue
                    start = folded.find(term)
                    if start >= 0:
                        total += 1
                        if len(matches) < 50:
                            token = ids[bisect_right(starts, start) - 1]
                            matches.append({"page": page, "token": token, "line": text})
                        break
        return {"matches": matches, "total": total, "available": available, "pages": len(pages)}
