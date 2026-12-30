"""引文核对：原句和出处都要在读到的内容里对得上。"""
from types import SimpleNamespace

from cyber_worker.automation.agent.guards.finish import content_problems
from cyber_worker.engine.cite import Sources
from cyber_worker.engine.voice.quotations import Quote, flaw, quotes, unproved

PAGE = "海棠 宋·陈与义《春寒》：二月巴陵日日风，春寒未了怯园公。海棠不惜胭脂色，独立蒙蒙细雨中。"


def test_a_line_given_to_the_wrong_author_is_caught():
    unseen, elsewhere = unproved('- 出处：李清照"海棠不惜胭脂色，独立蒙蒙细雨中"', [PAGE])
    assert not unseen and elsewhere == [Quote("李清照", "海棠不惜胭脂色，独立蒙蒙细雨中")]
    assert flaw('- 出处：陈与义《春寒》"海棠不惜胭脂色，独立蒙蒙细雨中"', [PAGE]) is None


def test_a_line_never_read_is_caught():
    told = flaw('《城南联句》"孟郊连辉照琼莹"', [PAGE])
    assert told and "孟郊连辉照琼莹" in told[0] and "没核实" in told[1]


def test_punctuation_and_a_skipped_clause_do_not_matter():
    assert flaw("《春寒》“二月巴陵日日风……独立蒙蒙细雨中”", [PAGE]) is None
    assert flaw("《诗经·郑风·野有蔓草》「有美一人 清扬婉兮」", ["诗经 国风·郑风 有美一人，清扬婉兮。"]) is None


def test_the_origin_must_be_near_the_line():
    far = "李清照" + "字" * 2000 + "海棠不惜胭脂色，独立蒙蒙细雨中"
    assert flaw('出处：李清照"海棠不惜胭脂色，独立蒙蒙细雨中"', [far])


def test_short_words_kinds_and_plain_titles_pass():
    assert quotes('《论语》"不惑"，出自宋词"好在半胧溪月"，看过《春寒》这首诗，他说"今天我们去公园玩"') == []


def test_only_answers_that_looked_things_up_are_checked():
    run = SimpleNamespace(text="起名", sources=Sources(), cards=[])
    line = '出处：李清照"海棠不惜胭脂色，独立蒙蒙细雨中"[1]'
    assert not [t for t, _ in content_problems(run, line) if "引的原话" in t]
    run.sources.add("海棠诗", "https://ex.com/1", PAGE)
    assert [t for t, _ in content_problems(run, line) if "引的原话" in t]
