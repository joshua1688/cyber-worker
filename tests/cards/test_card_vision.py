import cv2
import numpy as np

from cyber_worker.automation.vision.cards import glyphs
from cyber_worker.automation.vision.cards.table import SeenCard, rows


def _club():
    m = np.zeros((40, 40), np.uint8)
    for c in ((20, 10), (10, 23), (30, 23)):
        cv2.circle(m, c, 9, 1, -1)
    cv2.rectangle(m, (18, 20), (22, 34), 1, -1)
    return _tight(m)


def _spade():
    m = np.zeros((40, 40), np.uint8)
    cv2.fillPoly(m, [np.array([[20, 2], [37, 24], [3, 24]])], 1)
    cv2.circle(m, (12, 24), 8, 1, -1)
    cv2.circle(m, (28, 24), 8, 1, -1)
    cv2.rectangle(m, (18, 26), (22, 36), 1, -1)
    return _tight(m)


def _tight(m):
    ys, xs = np.nonzero(m)
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def test_club_and_spade_by_side_notches():
    assert glyphs.suit_by_shape(_club(), "black")[0] == "♣"
    assert glyphs.suit_by_shape(_spade(), "black")[0] == "♠"


def test_rows_split_two_piles_on_one_line():
    def card(x, y):
        return SeenCard("5", "♠", (x, y, x + 10, y + 20))
    left = [card(10 + 15 * i, 50) for i in range(3)]
    right = [card(400 + 15 * i, 52) for i in range(2)]
    piles = rows(left + right)
    assert [len(p) for p in piles] == [3, 2]
