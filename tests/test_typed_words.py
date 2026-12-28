"""Where the images start in a continuous typed text, when some of them were read badly, in part or not at all."""

import random

import pytest

from heocr_proofreader import imported, typed_words

rng = random.Random(3)
WORDS = ["".join(rng.choice("אבגדהוזחטיכלמנסעפצקרשת") for _ in range(rng.randint(3, 7))) for _ in range(1500)]
BOOK = [rng.choices(WORDS, k=100 + 7 * (n % 4)) for n in range(8)]
TYPED = [word for page in BOOK for word in page]
STARTS = [sum(map(len, BOOK[:n])) for n in range(8)]


def cut(read):
    return typed_words.cut(TYPED, read, imported._aligned)


def test_every_image_read_well_starts_at_its_word():
    found = cut(BOOK)
    assert (found.starts, found.unsure) == (STARTS, [])


@pytest.mark.parametrize("wrong", [.1, .2, .3])
def test_misread_words_do_not_move_a_start_silently(wrong):
    noise = random.Random(7)
    found = cut([[word if noise.random() > wrong else word[:-1] + "ץ" for word in page] for page in BOOK])
    assert all(abs(a - b) <= 1 or n in found.unsure for n, (a, b) in enumerate(zip(found.starts, STARTS)))


@pytest.mark.parametrize("part", [.2, .5, .8])
def test_an_image_read_in_part_is_named(part):
    whole = len(BOOK[4])
    top, foot = BOOK[4][:int(whole * part)], BOOK[4][int(whole * part):]
    assert cut([*BOOK[:4], top, *BOOK[5:]]).unsure == [5]  # where the next image starts
    assert cut([*BOOK[:4], foot, *BOOK[5:]]).unsure == [4]


def test_images_not_read_share_the_text_between_their_neighbours():
    found = cut([*BOOK[:3], [], [], *BOOK[5:]])
    assert found.starts[:4] == STARTS[:4] and found.starts[5:] == STARTS[5:]
    assert abs(found.starts[4] - STARTS[4]) < 15 and found.unsure == [3, 4, 5]
    assert cut([[], *BOOK[1:]]).starts == STARTS
    assert cut([*BOOK[:7], []]).starts == STARTS


def test_a_cover_and_a_blank_image_take_no_text():
    found = cut([["כותר", "הספר"], [], *BOOK[:4], [], *BOOK[4:], []])
    assert found.starts == [None, None, *STARTS[:4], None, *STARTS[4:], None] and found.unsure == []


HEAD = "סיפורי הים הגדול והנמל הישן".split()


@pytest.mark.parametrize("head, number, read", [
    ([], "foot", "all"), ([], "top", "all"), (HEAD, "top", "all"), (HEAD, "foot", "all"),
    ([], "foot", "none"), ([], "foot", "some"), ([], "top", "some")])
def test_typed_page_numbers_and_running_heads_stay_on_their_own_image(head, number, read):
    typed, starts, edges = [], [], []
    for n, page in enumerate(BOOK):
        figure = [str(470 + n)]
        above, below = head + (figure if number == "top" else []), figure if number == "foot" else []
        starts.append(len(typed))
        typed += above + page + below
        edges.append((above, below) if read == "all" or read == "some" and n != 3 else ([], []))
    found = typed_words.cut(typed, BOOK, imported._aligned, edges)
    assert (found.starts, found.unsure) == (starts, [])


def test_a_head_longer_than_the_search_that_was_not_typed_changes_nothing():
    long = [f"ראש{chr(1488 + n % 22)}{chr(1488 + n // 22)}" for n in range(60)]
    found = typed_words.cut(TYPED, BOOK, imported._aligned, [(long, long)] * 8)
    assert (found.starts, found.unsure) == (STARTS, [])


def test_heads_and_numbers_that_were_not_typed_change_nothing():
    found = typed_words.cut(TYPED, BOOK, imported._aligned, [(HEAD, [str(470 + n)]) for n in range(8)])
    assert (found.starts, found.unsure) == (STARTS, [])


NOTES = [["הערה", "ראשונה", "ארוכה", "למדי"], ["שם"], ["הערה", "אחרונה", "על", "הנהר", "הגדול", "שבדרך"]]


def test_a_note_is_where_it_is_printed():
    foot = [NOTES[0], NOTES[1], NOTES[2]]
    assert typed_words.homes(NOTES, [0, 1, 2], foot, imported._aligned) == [[(0, 0)], [(1, 0)], [(2, 0)]]
    together = [[], [], [], [*NOTES[0], "שס", *NOTES[2]]]  # the short one was misread, and goes with the others
    assert typed_words.homes(NOTES, [0, 1, 2], together, imported._aligned) == [[(3, 0)]] * 3
    goes_on = [NOTES[0], NOTES[1], NOTES[2][:3], NOTES[2][3:]]
    assert typed_words.homes(NOTES, [0, 1, 2], goes_on, imported._aligned)[2] == [(2, 0), (3, 3)]
    assert typed_words.homes(NOTES, [0, 1, 2], [[], [], [], []], imported._aligned) == [[(0, 0)], [(1, 0)], [(2, 0)]]
