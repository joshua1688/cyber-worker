"""查过网的回答：对不上出处的句子只改那几句，改不了的就地注明。"""
import json

import pytest

from cyber_worker.engine import cite, touch_up
from cyber_worker.engine.attribution import Claim
from cyber_worker.engine.touch_up import UNVERIFIED, repair


class FakeLLM:
    def __init__(self, *fixes):
        self.fixes, self.asks = fixes, []

    def chat(self, messages, **kw):
        self.asks.append(messages[-1].content)
        return json.dumps({"fixes": [{"i": i, "new": t} for i, t in enumerate(self.fixes, 1)]}, ensure_ascii=False)


def sources():
    s = cite.Sources()
    s.add("价格", "https://a.example/1", "集采以后，单颗种植牙均价从 15000 元降到 6000 到 7000 元。医保不报种植体。")
    s.add("科室", "https://a.example/2", "口腔科主任")
    s.lost("https://a.example/2")
    return s


ANSWER = ("## 价格\n\n- 单颗均价 8000 元[1]。\n- 主任在第一医院坐诊[2]。\n- 用户预算 20000。\n\n"
          "## 什么时候去\n\n- 脸肿、发烧 39 度马上去医院[1]。")


def test_only_the_doubtful_sentences_are_asked_about_and_replaced():
    llm = FakeLLM("单颗均价 6000 到 7000 元[1]。", "")
    got = repair(llm, ANSWER, sources(), "我预算 20000")
    assert len(llm.asks) == 1 and "8000 在标的来源里找不到" in llm.asks[0] and "39 度" not in llm.asks[0]
    assert "- 单颗均价 6000 到 7000 元[1]。" in got.answer and "主任" not in got.answer and UNVERIFIED not in got.answer
    assert (got.fixed, got.noted) == (2, 0) and "发烧 39 度马上去医院[1]。" in got.answer  # 就医提醒一个字不动


def test_a_fix_with_new_unsupported_figures_is_refused_and_the_sentence_is_noted():
    got = repair(FakeLLM("单颗均价 5500 元[1]。"), ANSWER, sources(), "我预算 20000")
    assert "单颗均价 8000 元[1]。" in got.answer and "5500" not in got.answer
    assert "主任在第一医院坐诊。" in got.answer and got.noted == 2  # 打不开的那个编号去掉了
    assert got.answer.endswith(f"「单颗均价 8000 元」「主任在第一医院坐诊」{UNVERIFIED}")  # 正文不插注，末尾一句说清


def test_without_a_model_or_in_time_everything_is_noted():
    class Slow:
        def chat(self, *a, **k):
            import time
            time.sleep(0.3)
            return "{}"

    for llm in (None, Slow()):
        got = repair(llm, ANSWER, sources(), "我预算 20000", seconds=0.05)
        assert got.noted == 2 and got.answer.count(UNVERIFIED) == 1


def test_a_table_row_keeps_its_cells():
    table = "| 项目 | 价格 |\n|---|---|\n| 单颗 | 8000 元[1] |"
    assert repair(FakeLLM("单颗 7000 元[1]"), table, sources()).answer.endswith(
        f"| 单颗 | 8000 元[1] |\n\n「单颗 8000 元」{UNVERIFIED}")
    assert repair(FakeLLM("| 单颗 | 7000 元[1] |"), table, sources()).answer.endswith("| 单颗 | 7000 元[1] |")


def test_warnings_are_not_softened():
    s = cite.Sources()
    s.add("药", "https://a.example/3", "外用浓度 20%")
    got = repair(FakeLLM("浓度 20%[1]。"), "浓度 50%，有肝损伤风险[1]。", s)
    assert "肝损伤风险" in got.answer and got.noted == 1


def test_figures_never_read_and_a_clean_answer():
    s = sources()
    assert [d.why for d in touch_up.doubts("一共 4371 元。", s, unread={"4371"})] == ["4371 没有读到过"]
    clean = "单颗均价 6000 到 7000 元[1]。"
    llm = FakeLLM()
    assert repair(llm, clean, s).answer == clean and not llm.asks


def test_a_long_answer_is_polished_only_on_the_lines_that_need_it():
    from cyber_worker.engine.voice.rewrite import on_lines
    text = "\n".join(["第一行" * 100, "坏的一行", "第三行" * 100])
    sent = []

    def rewrite(part):
        sent.append(part)
        return "好的一行"

    assert on_lines(text, ["坏的"], rewrite).split("\n")[1] == "好的一行" and sent == ["坏的一行"]
    assert on_lines(text, ["坏的"], lambda part: "多了\n一行") == text and on_lines(text, ["找不到"], rewrite) == text


def test_a_partner_the_user_never_mentioned_is_taken_out_of_the_answer():
    line = "剩下的钱请你男朋友吃顿好的。"
    llm = FakeLLM("剩下的钱吃顿好的。")
    assert repair(llm, line, cite.Sources(), "牙刷 899 块").answer == "剩下的钱吃顿好的。" and "没说过" in llm.asks[0]
    assert repair(None, line, cite.Sources(), "牙刷 899 块").answer == line  # 改不了就照原样，不注明出处
    assert not touch_up.doubts(line, cite.Sources(), "给男朋友买的牙刷")
    assert not touch_up.doubts("要是你孩子也用，买两支。", cite.Sources(), "牙刷 899 块")


def test_a_price_in_a_table_is_noted_instead_of_left_blank():
    table = "| 部位 | 价位 |\n|---|---|\n| 上衣 | 衬衫，129–199[1] |"
    got = repair(FakeLLM("| 上衣 | 衬衫 |"), table, sources())
    assert "129–199" in got.answer and UNVERIFIED in got.answer and got.fixed == 0


def test_the_total_under_a_table_follows_a_corrected_price():
    from cyber_worker.engine.voice import table_total
    head = "| 配件 | 价格（元） | 为什么 |\n|---|---|---|\n"
    before = (head + "| 显卡 | 2200–2400 | 能玩 2K |\n| 内存 | 700[3] | 16GB 够 |\n\n**合计：约 2900–3100 元**，剩 600 左右缓冲。"
              "\n\n## 一句话\n\n总共 3000 左右，剩 600 加条内存。换新的更省心。\n运费一共 20 元。")
    after = before.replace("2200–2400", "2689")
    got = table_total.carry(before, after)
    assert "**合计：约 3389 元**，剩 211 左右缓冲。" in got
    assert "总共 3389 左右，剩 211 加条内存。" in got and "运费一共 20 元" in got
    assert table_total.carry(before, before) == before
    over = table_total.carry(before.replace("剩 600", "剩 100"), after.replace("剩 600", "剩 100"))
    assert "总共 3389 左右，超出预算约 289 元。换新的更省心。" in over  # 没有余钱了，拿余钱打算的话不留
    gap = after.replace("2689", "")  # 有一格没写数：不动合计
    assert table_total.carry(before, gap) == gap


def test_times_in_a_plan_need_no_source_and_cells_are_never_emptied():
    from cyber_worker.engine.cite import Sources
    plan = "| 时间 | 去哪 | 花多少 |\n|---|---|---|\n| 12:00–13:30 | 老街吃饭 | 60[1] |"
    s = Sources()
    s.add("攻略", "https://a.cn/1", "老街吃饭人均 60")
    assert repair(None, plan, s, unread={"12", "00", "13", "30"}).answer == plan
    wrong = plan.replace("60[1]", "75，还能拍照[1]")
    got = repair(FakeLLM('{"fixes": [{"i": 1, "new": "| | 老街吃饭 | 60[1] |"}]}'), wrong, s).answer
    assert "12:00–13:30" in got


def test_many_unsourced_places_share_one_note_at_the_end():
    from cyber_worker.engine.cite import Sources
    s = Sources()
    s.add("行情", "https://a.cn/1", "显卡 2599 元")
    rows = "| 配件 | 价格 |\n|---|---|\n| 甲 | 311 |\n| 乙 | 522 |\n| 丙 | 733 |"
    got = repair(None, f"{rows}\n\n**合计：约 1566 元**，先这样。", s, unread={"311", "522", "733", "1566"}).answer
    assert got.endswith(f"\n\n「甲 311」「乙 522」「丙 733」{UNVERIFIED}") and "| 甲 | 311 |" in got
    assert "合计：约 1566 元**，先这样。" in got  # 合计是加出来的，不注


def test_words_to_copy_and_send_never_carry_a_note():
    from cyber_worker.engine.cite import Sources
    s = Sources()
    s.add("行情", "https://a.cn/1", "月薪 12000")
    answer = "可以这样说：\n\n> 我把接口从 2 秒降到了 200 毫秒。\n\n行情是 18000 元。"
    got = repair(None, answer, s, unread={"200", "18000"}).answer
    assert "200 毫秒。\n" in got and got.count(UNVERIFIED) == 1


def test_the_next_episode_worked_out_from_the_weekly_day_is_kept():
    from datetime import date, timedelta

    from cyber_worker.engine.cite import Sources
    s = Sources()
    s.add("更新时间", "https://a.cn/1", "更新至第114话，每周日11:00更新")
    day = date.today() + timedelta(days=(6 - date.today().weekday()) % 7 or 7)
    said = "现在更新到第 114 集[1]，每周日更新[1]。\n下一集（第 115 集）预计{}月{}日出。"
    unread = {"115", str(day.month), str(day.day)}
    right = said.format(day.month, day.day)
    assert repair(None, right, s, unread=unread).answer == right
    wrong = day + timedelta(days=1)
    assert UNVERIFIED in repair(None, said.format(wrong.month, wrong.day), s, unread={str(wrong.day)}).answer


def test_a_difference_worked_out_from_two_known_figures_needs_no_source():
    from cyber_worker.engine.cite import Sources
    s = Sources()
    s.add("录取线", "https://a.cn/1", "第一段最低线 543 分")
    row = "| 批次 | 线 | 够不够 |\n|---|---|---|\n| 第一段 | 543分 | 差{}分[1] |"
    assert repair(None, row.format(63), s, said="大概 480 分").answer == row.format(63)
    assert UNVERIFIED in repair(None, row.format(85), s, said="大概 480 分").answer


def test_a_right_figure_with_the_wrong_mark_gets_the_right_one():
    from cyber_worker.engine.cite import Sources
    s = Sources()
    s.add("报名", "https://a.cn/1", "报名从五月开始。")
    s.add("收费", "https://a.cn/2", "公办一级幼儿园保育教育费每月 650 元。伙食费另收。")
    answer = "公办一级幼儿园保育教育费每月 650 元[1]。"
    assert repair(None, answer, s).answer == "公办一级幼儿园保育教育费每月 650 元[2]。"
    elsewhere = Sources()
    elsewhere.add("报名", "https://a.cn/1", "报名从五月开始。")
    elsewhere.add("别的", "https://a.cn/3", "公办一级幼儿园每月有活动。" + "风景很好。" * 9 + "停车场有 650 个车位。")
    assert UNVERIFIED in repair(None, answer.replace("650 元", "650 元、押金 300 元"), elsewhere).answer


def test_a_cell_may_not_be_turned_into_a_dash():
    from cyber_worker.engine.touch_up import _blanked
    assert _blanked("| 基准 | 3238 |", "| 基准 | — |") and not _blanked("| 基准 | — |", "| 基准 | — |")


def test_a_fix_that_only_digs_out_the_figure_is_refused():
    from cyber_worker.engine.touch_up import hollowed
    s = sources()
    got = repair(FakeLLM("每月多约 元，一年多拿 元。"), "每月多约 570 元，一年多拿 6840 元[1]。", s).answer
    assert "每月多约 570 元" in got
    assert hollowed("烧到 38.5 以上再吃药", "烧到以上再吃药") and hollowed("一共约 3.2 万。", "一共约 万。")
    assert not hollowed("单颗均价 8000 元，要先拍片", "要先拍片") and not hollowed("评分 4.8，口碑好", "口碑好")


def test_a_lead_in_goes_with_its_emptied_list():
    s = sources()
    answer = "以下几家都靠谱：\n- 甲医院均价 8000 元[1]\n\n别的照旧。"
    assert repair(FakeLLM(""), answer, s).answer == "别的照旧。"


def test_worked_out_results_need_no_source():
    s = sources()
    row = "| 项目 | 算式 | 金额 |\n|---|---|---|\n| 基础 | 8433 × 15% | 1265 元 |"
    assert repair(None, row, s, unread={"1265"}).answer == row
    line = "一天 6500 × 3 = 19500 元。"
    assert repair(None, line, s, unread={"19500"}).answer == line


def test_a_worked_out_figure_may_carry_a_thousands_comma():
    line = "基础养老金每月 1,307 元[1]。"
    assert repair(None, line, sources(), said="1307.33 1307", unread={"1,307"}).answer == line
    line = "基础养老金每月 1,307 元。"
    assert repair(None, line, sources(), said="1307.33 1307", unread={"1,307"}).answer == line
    assert UNVERIFIED in repair(None, line, sources(), unread={"1,307"}).answer


def test_a_big_difference_may_come_from_a_table_further_up():
    table = "| 方案 | 每月 |\n|---|---|\n| 20 年 | 3,763 |\n| 15 年 | 2,704 |\n\n**多交几年**\n\n"
    good, bad = "- 每月多领 1,059 元", "- 每月多领 1,200 元"
    known = "3763 2704"
    assert repair(None, table + good, sources(), said=known, unread={"1,059"}).answer == table + good
    assert UNVERIFIED in repair(None, table + bad, sources(), said=known, unread={"1,200"}).answer


@pytest.mark.parametrize("text,urgent", [
    ("胸口疼直接打 120", True), ("**立刻 120，别等周一**", True), ("拨打 110 / 120 求助", True), ("马上去医院", True),
    ("买房贷 120 万，月供 4,977 元", False), ("120㎡ 以下能贴息", False), ("打折后 120 元", False), ("位次 120583", False),
    ("直接 1200 元拿下", False), ("抢救的黄金时间是前 120 分钟", False),
])
def test_only_the_emergency_number_exempts_a_sentence(text, urgent):
    assert bool(touch_up._URGENT.search(text)) is urgent


def test_the_number_inside_a_link_that_was_found_is_not_an_unsupported_figure():
    from cyber_worker.engine.cite import Source, Sources
    page = Source(1, "迪卡侬紧身裤", "https://www.example.com/p/139770320/", "迪卡侬紧身裤到手 79.9 元")
    video = Source(2, "视频", "https://b.example.com/v/77?from=88123&x=9", "299 元")
    here = Sources([page, video])
    for link in ("https://www.example.com/p/139770320/ [1]", "https://b.example.com/v/77?from=88123&x=9 [2]"):
        answer = f"- 价格：79.9 元 [1]\n- 链接：{link}"
        assert touch_up.doubts(answer, here) == [] and repair(None, answer, here).answer == answer
    made_up = touch_up.doubts("- 链接：https://www.example.com/p/555666777/ [1]", here)
    assert len(made_up) == 1  # 没见过的网址照样核对


def test_a_figure_the_rest_of_the_answer_still_uses_is_not_just_deleted():
    assert touch_up._still_used("到时候最少要 18 件", "到时候最少件数会提高", "| 凑到 18 件 | 省 40 元 |")
    assert not touch_up._still_used("到时候最少要 18 件", "到时候最少要 20 件 [2]", "| 凑到 18 件 |")  # 换成查到的数，照改
    assert not touch_up._still_used("到时候最少要 18 件", "到时候最少件数会提高", "| 凑到 180 件 |")


def test_a_clock_time_is_quoted_whole_and_the_part_with_the_missing_figure_is_picked():
    row = "| 时间 | 安排 |\n|---|---|\n| 07:15 | 坐 T2185 出发 |"
    got = repair(None, row, sources(), unread={"2185"})
    assert got.answer.endswith(f"「07:15 坐 T2185 出发」{UNVERIFIED}")


TRIP = "单程票价 120 元。\n\n| 项目 | 单价 | ×3 人 |\n|---|---|---|\n| 车票往返 | {} | {} |"


@pytest.mark.parametrize("each, total, right", [(240, 720, True), (250, 750, False), (240, 700, False)])
def test_a_round_trip_and_a_total_for_several_people_are_worked_out_not_looked_up(each, total, right):
    got = touch_up.doubts(TRIP.format(each, total), sources(), unread={str(each), str(total)})
    assert (not got) == right


@pytest.mark.parametrize(("line", "right"), [
    ("- 位置宽 80cm，机身 668mm，还剩 13cm。", True), ("- 位置宽 80cm，机身 668mm，还剩 13.2cm。", True),
    ("- 位置宽 80cm，机身 668mm，还剩 25cm。", False), ("- 限重 20kg，箱子 3500g，还剩 16.5kg。", True),
    ("- 限重 20kg，箱子宽 35cm，还剩 19.7kg。", False)])
def test_what_is_left_between_two_units_is_worked_out_not_looked_up(line, right):
    text = line.strip("- 。")
    claim = Claim(2, len(line), text, (), raw=text)
    num = text.rsplit("还剩 ", 1)[1].rstrip("cmkg")
    assert touch_up._subtracted(num, claim, "", line) is right

