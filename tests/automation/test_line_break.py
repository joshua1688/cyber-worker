"""字幕折行：不拆词，每行放得下。"""
import sys

import pytest

from cyber_worker.automation.media import line_break

mac = pytest.mark.skipif(sys.platform != "darwin", reason="用的是 macOS 自带的分词")


@mac
@pytest.mark.parametrize("text, whole", [
    ("你们真的不知道体脂率高的人每天", ["体脂率"]),
    ("之前确实也谈过一个三年的女朋友的", ["谈过", "一个", "女朋友"]),
    ("就再比如说点点外卖这个东西吧", ["外卖", "东西"]),
    ("就是用一句话来概括一下这段关系", ["一句话", "概括"]),
    ("因为我们老师我们老师跟我们说大啊", ["老师"]),
])
def test_words_stay_on_one_line(text, whole):
    lines = line_break.wrap(text, 11)
    assert "".join(lines) == text and all(len(x) <= 11 for x in lines) and len(lines) == 2
    assert all(any(w in x for x in lines) for w in whole)


@mac
def test_no_lone_word_on_its_own_line():
    for text in ("就跟他分手的时候", "因为我社交能力", "而且我说实话啊 Cool"):
        assert min(map(line_break.width, line_break.halve(text))) > line_break.LONE


def test_short_lines_and_full_lines():
    assert line_break.wrap("一共十个字的短句子啊", 11) == ["一共十个字的短句子啊"]
    full = "国" * 22
    assert line_break.wrap(full, 11) == ["国" * 11, "国" * 11]


def test_without_a_word_splitter_the_rules_still_hold(monkeypatch):
    monkeypatch.setitem(sys.modules, "Foundation", None)
    lines = line_break.wrap("之前确实也谈过一个三年的女朋友的", 11)
    assert any("一个" in x for x in lines) and not any(x[0] in line_break.NO_START for x in lines)
