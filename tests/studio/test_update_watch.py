"""自动检查更新：每天查一次，新版本在聊天里说一次。"""
from types import SimpleNamespace

import pytest

from cyber_worker.studio import updates
from cyber_worker.studio.state import Studio
from cyber_worker.studio.wiring.update_watch import ACTION, CHECK_EVERY, UpdateWatch, announcement

NEW = updates.Release("1.1.0", ["能打麻将了。", "设置更短"], "https://x/a.dmg", "https://x")


class Store:
    def __init__(self):
        self.items = []

    def load(self, *a):
        return self.items

    def save(self, items, *a):
        self.items = items


class World:
    def __init__(self, store=None):
        self.said, self.looks, self.found, self.time, self.is_busy = [], 0, NEW, 1_000_000.0, False
        live = SimpleNamespace(busy=lambda: self.is_busy, mention=lambda text, action: self.said.append((text, action)))
        self.studio = SimpleNamespace(update_check=True)
        self.st = Studio(app=SimpleNamespace(config=SimpleNamespace(studio=self.studio)), live=live)
        self.published = []
        self.watch = UpdateWatch(self.st, lambda: "1.0.0", self.published.append, store or Store(), self._find, lambda: self.time)

    def _find(self, current):
        self.looks += 1
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


@pytest.fixture
def w():
    return World()


def test_a_new_version_is_told_once_with_a_button(w):
    w.watch.tick()
    w.time += CHECK_EVERY
    w.watch.tick()
    assert w.looks == 2 and w.said == [(announcement(NEW.as_dict()), ACTION)]
    assert "1.1.0" in w.said[0][0] and "能打麻将了；设置更短" in w.said[0][0]
    assert len(w.published) == 1  # 设置页只在变了的时候换


def test_it_is_not_told_again_after_a_restart_but_the_next_version_is():
    store = Store()
    World(store).watch.tick()
    again = World(store)
    again.watch.tick()
    assert again.said == [] and again.st.update["version"] == "1.1.0"
    again.found, again.time = updates.Release("1.2.0", [], "", ""), again.time + CHECK_EVERY
    again.watch.tick()
    assert len(again.said) == 1


def test_it_looks_once_a_day_and_retries_when_offline(w):
    w.found = updates.UpdateUnavailable("off")
    w.watch.tick()
    w.found = None
    w.watch.tick()
    w.watch.tick()
    assert w.looks == 2 and w.said == []


def test_it_waits_until_the_assistant_is_free(w):
    w.is_busy = True
    w.watch.tick()
    assert w.said == []
    w.is_busy = False
    w.watch.tick()
    assert len(w.said) == 1 and w.looks == 1


def test_a_withdrawn_version_is_forgotten(w):
    w.watch.tick()
    w.found, w.time = None, w.time + CHECK_EVERY
    w.watch.tick()
    assert w.st.update is None


def test_switched_off_it_neither_looks_nor_tells(w):
    w.studio.update_check = False
    w.watch.tick()
    assert w.looks == 0 and w.said == []
