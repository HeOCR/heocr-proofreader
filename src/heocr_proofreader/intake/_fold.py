"""Find positive signs of a binding in a small grayscale preview."""

from PIL import Image


def _opens_at_edge(pixels, x: int, height: int, shoulder: int) -> bool:
    edge_shadows = []
    for edge in (range(round(height * .22)), range(height - 1, round(height * .78), -1)):
        papers = [min(pixels[x - 3 * shoulder, y], pixels[x + 3 * shoulder, y]) for y in edge]
        for y, paper in zip(edge, papers):
            # A binding can open into a wider cleft between the leaf edges.
            if paper >= 155 and all(pixels[column, y] + 35 < paper
                                    for column in range(x - shoulder, x + shoulder + 1)):
                return True

        # A tightly bound book may have no visible opening. Look for a
        # curved shadow just inside the edge where paper meets dark backing.
        start = next((i for i, paper in enumerate(papers) if paper >= 160), None)
        if start is None or start < 2 or min(papers[:start]) > 95:
            continue
        contrast = sorted(min(pixels[x - 2 * shoulder, y], pixels[x + 2 * shoulder, y]) - pixels[x, y]
                          for y in edge[start:start + round(.055 * height)])
        if len(contrast) >= 8:
            low, high = contrast[len(contrast) // 6], contrast[-1 - len(contrast) // 6]
            if high >= 38 and high - low >= 25:
                return True
            edge_shadows.append((high, high - low))
    # A faint binding can still be supported by tapered shadows at both
    # physical edges. A uniform crease does not change at either end.
    return (len(edge_shadows) == 2 and all(high >= 30 and change >= 6 for high, change in edge_shadows)
            and max(high for high, _ in edge_shadows) >= 54
            and max(change for _, change in edge_shadows) >= 13)


def _falls_into_shadow(pixels, x: int, height: int, shoulder: int) -> bool:
    """The paper bends down into the binding, so on one side at least it darkens step by step towards the fold, from top to
    bottom. Beside a crease in a flat sheet, a printed rule or the white between two columns it does not."""
    bands = 8
    for side in (-1, 1):
        bent = 0
        for band in range(bands):
            rows = range(round(height * (.06 + .11 * band)), round(height * (.06 + .11 * (band + 1))))
            # The paper between the lines of print, at six distances from the fold: the farthest first.
            paper = [sorted(pixels[x + side * step * shoulder, y] for y in rows)[3 * len(rows) // 4] for step in range(6, 0, -1)]
            bent += (paper[0] - paper[-1] >= 14 and paper[0] - paper[3] >= 5
                     and all(near <= far + 2 for far, near in zip(paper, paper[1:])))
        if bent >= .75 * bands:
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
    if contrasts[best] < .40 * len(rows):
        return None
    neighbours = contrasts[max(0, best - 1):best] + contrasts[best + 1:best + 2]
    x = middle[best]
    clear = contrasts[best] >= .54 * len(rows) and max(neighbours, default=0) >= .40 * len(rows)
    # On a light background the edges of the leaves do not show, and the fold can be faint; the bent paper still tells.
    if not (clear and _opens_at_edge(pixels, x, height, shoulder)) and not _falls_into_shadow(pixels, x, height, shoulder):
        return None
    # Table rules or other ink joining both sides veto a vertical cut.
    crossed = sum(
        all(pixels[column, y] < 180 for column in range(x - 2 * shoulder, x + 2 * shoulder + 1))
        for y in range(round(height * .08), round(height * .92))
    )
    if crossed >= 2:
        return None
    return x / width
