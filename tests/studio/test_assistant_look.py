"""换页时助手窗像没动过：上一页的样子要在页面第一次画出来之前就摆上。"""
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "src/cyber_worker/studio/static"
OWN_LAYOUT = {"phone.html", "scene.html"}   # 手机页、直播场景：助手窗一直铺满，不恢复


PAGES = sorted(p for p in STATIC.glob("*.html") if "/static/assistant.js" in p.read_text(encoding="utf-8"))


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_pages_put_the_last_look_up_first_thing(page):
    first = re.search(r"<body[^>]*>\s*(<[^>]+>)", page.read_text(encoding="utf-8"))[1]
    assert (first == '<script src="/static/assistant-look.js">') == (page.name not in OWN_LAYOUT)


def test_the_stand_in_keeps_room_for_the_scrollbar():
    """样子不能滚、没有滚动条：离开时记下它占多宽，摆出来时照样空着，字换行才和真的窗口一样。"""
    root = Path(__file__).parents[2] / "src/cyber_worker/studio/static"
    assert "gutter = body.offsetWidth - body.clientWidth" in (root / "assistant/resume.js").read_text("utf-8")
    look = (root / "assistant-look.js").read_text("utf-8")
    assert "paddingRight" in look and "+ gutter" in look
