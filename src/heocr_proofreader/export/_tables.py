"""Which words of a page stand in which cell of a ruled table, for the Ben-Yehuda export."""
from __future__ import annotations


def cells_of(table, lines, skip) -> dict[int, list[tuple[int, int]]]:
    """For each line of the table the cells of its words (its first row, and its first column from the left). Nothing when most
    cells are empty, or when the words' places are only estimated and run over the rules: then it is not known what is in which
    cell, and the lines stay text."""
    if not table.is_read(lines):
        return {}
    first = {(row, col): (table.spans[row, piece[0]][0], piece[0]) for row in range(table.rows) for piece in table.pieces(row) for col in range(piece[0], piece[1] + 1)}
    out: dict[int, list[tuple[int, int]]] = {}
    words = across = steps = tight = 0

    def ends(box):
        """The cells that a word or a line begins and ends in."""
        edge, y = .2 * (box[2] - box[0]), (box[1] + box[3]) / 2
        return {first.get(table.cell(x, y)) for x in (box[0] + edge, box[2] - edge)} - {None}

    for number, line in enumerate(lines):
        if number in skip or not line.box or line.kind in ('running_head', 'page_number'):
            continue
        middle = table.cell((line.box[0] + line.box[2]) / 2, (line.box[1] + line.box[3]) / 2)
        if middle is None:
            continue
        row = middle[0]
        # A word without a place, as one that was typed, goes with the word before it.
        last = first[middle] if len(ends(line.box)) == 1 else None
        places, before = [], None
        for token in (token for token in line.tokens if token.text.strip()):
            if token.box:
                same = last
                x = (token.box[0] + token.box[2]) / 2
                last = first[table.cell(x, (token.box[1] + token.box[3]) / 2) or min(
                    (cell for cell in first if cell[0] == row), key=lambda cell: abs(sum(table.cell_box(*cell)[::2]) / 2 - x))]
                across += len(ends(token.box)) > 1
                if before and same != last:  # from one cell to the next there is a rule with white on both sides
                    steps += 1
                    tight += max(before[0] - token.box[2], token.box[0] - before[2]) < .009
                before = token.box
            elif last is None:  # the line runs over the rules, and nothing tells where this word stands
                across += 1
            words += 1
            places.append(last or first[row, table.cols - 1])
        out[number] = places
    filled = {place for places in out.values() for place in places}
    return out if across <= max(1, .02 * words) and tight <= max(1, .05 * steps) and len(filled) >= .5 * len(set(first.values())) else {}
