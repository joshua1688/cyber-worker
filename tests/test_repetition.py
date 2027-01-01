"""写长清单时来回念同一句：认得出、留得住前面写好的，交之前数得清够不够、重没重。"""
from __future__ import annotations

import json

import pytest

from cyber_worker.engine import repetition
from cyber_worker.engine.voice import list_check
from cyber_worker.engine.voice.deliverable import flaws

HEAD = "".join(f"{i}. **名字{c}**\n   这一条讲的是{c * 3}的来历，和别的都不一样，出处写在《{c}书》第{i}卷里面。\n"
               for i, c in enumerate("甲乙丙丁戊己庚辛", 1))
DITHER = ("9. **名字丙** 不行重复了。\n   用 **名字丙**…\n   我换个：\n", "9. **名字丙** 算了。\n   我直接给最终版：\n",
          "9. **名字丙** 不行重复。\n   算了，我直接写最终答案：\n")
STUCK = HEAD + "".join(DITHER[i % 3] for i in range(40))


def test_dithering_is_stuck_and_the_good_part_is_kept():
    assert repetition.stuck_at(STUCK) >= len(HEAD) - 5
    raw = json.dumps({"think": "写好了", "result": STUCK}, ensure_ascii=False)[:-20]  # 工具参数，没写完
    kept = repetition.written(raw)
    assert "名字辛" in kept and kept.count("名字丙") <= 3


def test_normal_long_lists_are_not_stuck():
    assert repetition.stuck_at(HEAD) == -1
    rows = json.dumps([{"title": f"第{chr(0x4e00 + i * 7)}{chr(0x5e00 + i * 11)}件", "url": f"https://a.com/{i}"}
                       for i in range(200)], ensure_ascii=False)
    assert repetition.stuck_at(rows) == -1


@pytest.mark.parametrize("text, many", [
    ("帮我给孩子起 10 个名字", 10), ("推荐三部电影", 3), ("给我想两个标题，再找五个封面", 0), ("写 300 个字", 0),
    ("找最近 3 个月的账单", 0)])
def test_how_many_were_asked_for(text, many):
    assert list_check.asked(text) == many


def test_repeated_and_missing_items_are_named():
    ten = "\n".join(f"{i}. **名{c}**：好听" for i, c in enumerate("甲乙丙丁戊己庚辛甲乙", 1))
    assert "第 9 条和第 1 条都是「名甲」" in list_check.flaw("起 10 个名字", ten)[0]
    eight = "\n".join(ten.split("\n")[:8])
    assert "只有 8 个" in list_check.flaw("起 10 个名字", eight)[0] and "只有 8 个" in flaws("起 10 个名字", eight)
    assert list_check.flaw("起 10 个名字", eight + "\n只想到这 8 个") is None


def test_same_name_with_another_story_is_fine_when_no_number_was_asked():
    assert list_check.flaw("排一份拼假表", "1. 元旦：请 1 天连休 4 天\n2. 清明：不用请\n3. 元旦：后年，请 3 天") is None


def test_a_quoted_source_must_hold_a_character_of_the_name():
    ask = "给孩子起 3 个名字，说清出处：姓林"
    item = "{}. **林{}**\n寓意：好听。\n出处：{}\n"
    good = [item.format(1, "晚棠", "苏轼《海棠》“只恐夜深花睡去”"), item.format(2, "清和", "“首夏犹清和，芳草亦未歇”"),
            item.format(3, "予禾", "没有出处，取“禾”的字面意思")]
    assert list_check.flaw(ask, "\n".join(good)) is None
    bad = item.format(2, "书宁", "《诗经·小雅·天保》“天保定尔，亦孔之固”，“宁”取安定之意")
    told = list_check.flaw(ask, "\n".join([good[0], bad, good[2]]))
    assert told and "林书宁" in told[0] and "林晚棠" not in told[0]


def test_a_character_the_user_asked_for_counts_as_found():
    ask = "起 3 个名字，姓欧阳，要用川字"
    names = [f"{i}. **欧阳川{c}**\n出处：“川流不息，渊澄取映”\n" for i, c in enumerate("岳白野", 1)]
    assert list_check.flaw(ask, "\n".join(names)) is None


def test_every_list_problem_is_told_at_once():
    names = ("林予宁", "林晚棠", "林书瑶", "林予宁")
    answer = "\n\n".join(f"{i}. **{n}**\n- 出处：《诗经·周南·关雎》「关关雎鸠，在河之洲」" for i, n in enumerate(names, 1))
    ask, told = list_check.flaw("帮我给孩子起 4 个名字，姓林，每个写出处", answer)
    assert "重样" in ask and "出处对不上" in ask and "重了" in told


def test_words_explaining_the_name_are_not_taken_as_the_quoted_text():
    from cyber_worker.engine.voice.list_check import unrelated_quotes
    answer = "\n\n".join([
        '1. **林知许**\n- 出处：《诗经·邶风·静女》"静女其姝，俟我于城隅"。"知许"：有"被懂得、被期许"之意。',
        '2. **林予清**\n- 出处：《诗经·郑风》"有美一人，清扬婉兮"。"予清"：给予一份清爽。',
        '3. **林书瑶**\n- 出处：《楚辞·九歌》"瑶席兮玉瑱"。'])
    assert unrelated_quotes("给孩子起 3 个名字，姓林", answer) == ["林知许"]


def test_records_with_the_same_shape_and_new_numbers_are_not_a_loop():
    def events(days):
        return "".join(f"BEGIN:VEVENT\\nUID:book-{d}@calendar\\nDTSTART:202701{d}T090000\\nDTEND:202701{d}T103000\\n"
                       "SUMMARY:硬笔书法\\nLOCATION:302教室\\nEND:VEVENT\\n" for d in days)
    assert repetition.stuck_at(events(range(10, 30))) == -1
    assert repetition.stuck_at(events([18] * 20)) >= 0  # 同一条一直写：还是卡住
