"""Find positive signs of a binding in a small grayscale preview."""

from PIL import Image


def _opens_at_edge(pixels, x: int, height: int, shoulder: int) -> bool:
    # A binding can open into a wider notch where the leaves meet the
    # background. A shadow of constant width could just be a crease.
    for edge in (range(round(height * .22)), range(height - 1, round(height * .78), -1)):
        for y in edge:
            paper = min(pixels[x - 3 * shoulder, y], pixels[x + 3 * shoulder, y])
            if paper < 155:
                continue
            if all(pixels[column, y] + 35 < paper for column in range(x - shoulder, x + shoulder + 1)):
                return True
    return False


def dark_fold(preview: Image.Image) -> float | None:
    """Return a sustained dark fold with evidence of two separate leaves."""
    width, height = preview.size
    rows = range(round(height * .08), round(height * .92), 2)
    if not rows or width < 80:
        return None
    shoulder = max(3, round(width * .014))
    middle = range(round(width * .38), round(width * .62))
    pixels = preview.load()
    contrasts = [
        sum(pixels[x, y] + 28 < min(pixels[x - shoulder, y], pixels[x + shoulder, y]) for y in rows)
        for x in middle
    ]
    best = max(range(len(contrasts)), key=contrasts.__getitem__)
    if contrasts[best] < .54 * len(rows):
        return None
    neighbours = contrasts[max(0, best - 1):best] + contrasts[best + 1:best + 2]
    if max(neighbours, default=0) < .40 * len(rows):
        return None

    x = middle[best]
    if not _opens_at_edge(pixels, x, height, shoulder):
        return None
    # Table rules or other ink joining both sides veto a vertical cut.
    crossed = sum(
        all(pixels[column, y] < 180 for column in range(x - 2 * shoulder, x + 2 * shoulder + 1))
        for y in range(round(height * .08), round(height * .92))
    )
    if crossed >= 2:
        return None
    return x / width
