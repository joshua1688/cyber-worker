import numpy as np
import pytest
from test_card_vision import _club
from test_things import MemStore

from cyber_worker.automation.cards.suits import suit_book
from cyber_worker.automation.vision.cards import glyphs
from cyber_worker.engine.things import ThingBook

P = "练习斗地主"


@pytest.fixture(autouse=True)
def _sure_club(monkeypatch):  # 这里只看存取，形状一律当作有把握的梅花
    monkeypatch.setattr(glyphs, "suit_by_shape", lambda m, colour: ("♣", 1.0))


def _page():
    m = _club()
    img = np.full((60, 60, 3), 255, np.uint8)
    h, w = m.shape
    img[10:10 + h, 10:10 + w][m > 0] = 0
    return img, [10, 10, 10 + w, 10 + h, "black"]


def test_sure_suits_go_into_the_thing_table_and_your_rename_wins():
    things = ThingBook(MemStore())
    img, part = _page()
    assert suit_book(things, P).suit(img, part) == "♣"
    [item] = things.items(P)
    assert item["name"] == "♣" and item["detail"] == "花色" and item["kind"] == "没用的"
    assert item["looks"][0]["pic"].startswith("data:image/png")
    things.rename(P, item["id"], "♠")  # 你在记忆里改了：这款游戏这个画法是黑桃
    assert suit_book(things, P).suit(img, part) == "♠"


def test_the_same_look_is_stored_once():
    things = ThingBook(MemStore())
    img, part = _page()
    book = suit_book(things, P)
    book.suit(img, part)
    book.suit(img, part)
    assert len(things.items(P)[0]["looks"]) == 1
