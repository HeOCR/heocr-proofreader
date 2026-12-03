"""Find the binding shadow in a preview of two facing pages."""

from PIL import Image


def dark_fold(image: Image.Image) -> float | None:
    """Return a narrow, sustained dark fold between brighter paper."""
    if image.width / image.height < 1.18:
        return None
    with image.convert("L") as preview:
        preview.thumbnail((550, 550))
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
        if max(contrasts[max(0, best - 1):best] + contrasts[best + 1:best + 2], default=0) < .40 * len(rows):
            return None

        x = middle[best]
        # A vertical table rule can be as dark as a fold, but it commonly
        # joins horizontal rules that run through the candidate on both sides.
        crossed = sum(
            all(pixels[column, y] < 180 for column in range(x - 2 * shoulder, x + 2 * shoulder + 1))
            for y in range(round(height * .08), round(height * .92))
        )
        if crossed >= 2:
            return None
        return x / width
