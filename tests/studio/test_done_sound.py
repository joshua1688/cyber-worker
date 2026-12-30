"""做完一件事的提示音：没有页面能放就由工作室放；只响一声；看视频、关了开关不响。"""
import time

import pytest

from cyber_worker.engine.growth import Work
from cyber_worker.studio import done_sound
from cyber_worker.studio.done_sound import DoneSound
from cyber_worker.studio.growth import TaskXp


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(done_sound, "GRACE", 0.05)


def test_the_studio_rings_once_when_no_page_does():
    rang = []
    s = DoneSound(lambda: rang.append(1), lambda: True)
    s.done()
    s.done()
    assert not s.just_rang()
    time.sleep(0.2)
    assert rang == [1] and s.just_rang()


def test_a_page_that_plays_it_or_a_playing_video_keeps_the_studio_quiet():
    rang = []
    s = DoneSound(lambda: rang.append(1), lambda: True)
    s.done()
    s.hold()
    time.sleep(0.2)
    assert rang == [] and not s.just_rang()
    s.done()  # 下一件照常响
    time.sleep(0.2)
    assert rang == [1]


def test_switched_off_means_silent():
    rang = []
    DoneSound(lambda: rang.append(1), lambda: False).done()
    time.sleep(0.2)
    assert rang == []


def test_a_repeated_task_without_points_still_rings_but_mere_talk_does_not():
    rang = []
    book = TaskXp(None, sound=DoneSound(lambda: rang.append(1), lambda: True))
    assert book.earn(Work(), "你好") is None
    time.sleep(0.2)
    assert rang == []
    book.earn(Work(asks=[{"tool": "click", "args": {"target": "e1"}, "steps": ["点一下"]}]), "点一下")
    time.sleep(0.2)
    assert rang == [1]
