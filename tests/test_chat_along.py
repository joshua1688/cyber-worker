"""连着聊天：盯新消息、一问一答、每句只发一次；对方走了、该停、用户插话就交回去。"""
import json
import queue

import pytest
from live_fakes import D
from planner_fakes import Script

from cyber_worker.automation.agent.tools import chat_along as tool
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.live import LiveRunner, Run
from cyber_worker.engine import chat_along as ca
from cyber_worker.engine.planner.checks import Rejected
from cyber_worker.engine.planner.situation import Situation
from cyber_worker.engine.planner.tools.show import _chat_along_form
from cyber_worker.engine.tone.generator import Persona

ME, THEM = 300, 20
ORDER = "匹配到人就跟对方连续聊天，直接发"


class Page:
    """假聊天页：截图认字那种（输入框里打的字是单独一项）；replies：我每发一句，对方接着说什么。"""

    def __init__(self, first="", replies=(), sends=True, types=True):
        self.said = [("左", first)] if first else []
        self.replies, self.sends, self.types = list(replies), sends, types
        self.draft, self.keys, self.sent = "", 0, []

    def items(self):
        rows = [("top", 180, 10, "在线 12 人")]
        rows += [(f"m{i}", ME if side == "右" else THEM, 60 + 40 * i, text) for i, (side, text) in enumerate(self.said)]
        rows.append(("box", 20, 900, self.draft or "说点什么"))
        return [*rows, ("btn", 360, 900, "发送")]

    def elements(self):
        return [(r, t) for r, _x, _y, t in self.items()]

    def rect(self, ref):
        return next(((x, y, 30.0, 30.0) for r, x, y, _t in self.items() if r == ref), None)

    def geometry(self):
        return WindowGeometry(0, 0, 400, 1000, 1.0)

    def click(self, ref):
        if ref == "btn":
            self.keys += 1
            if self.sends:
                self.said.append(("右", self.draft))
                self.sent.append(self.draft)
                self.draft = ""
                if self.replies and (r := self.replies.pop(0)):
                    self.said.append(("左", r))

    def type_char(self, ch):
        if self.types:
            self.draft += ch

    def press_key(self, key):
        raise AssertionError("有发送按钮就点按钮")


def runner(page, moves):
    r, t = LiveRunner(None), [0.0]
    r._sleep = lambda s: t.__setitem__(0, t[0] + s)
    r.chat_clock = lambda: t[0]
    r._mark = lambda *a: 0.0
    r._inbox = queue.Queue()
    asked, r.told = [], []

    def think(how, lines, log, closing="", own=(), silent=False, **_):
        r.told.append((closing, list(own), silent))
        asked.append(([x for x in lines if x.side == "左" and x.ref.startswith("m")], list(log)))
        return moves.pop(0) if moves else ca.Move()
    r.next_line = think
    return r, asked


def chat(r, page, run=None, **args):
    return r._chat_along(run or Run("r1", ORDER), D("chat_along", how="随便聊聊", **args), page, (0, 0, 400, 1000))


def say(text, theirs=""):
    return ca.Move(theirs, text, "", "box")


def test_keeps_answering_until_the_rounds_are_done():
    page = Page("你好呀", ["我在上海", "哈哈是的"])
    r, asked = runner(page, [say("嗨，你在哪", "你好呀"), say("上海最近冷吗", "我在上海")])
    out = chat(r, page, rounds=2)
    assert page.sent == ["嗨，你在哪", "上海最近冷吗"]
    assert "发了 2 句" in out and "对方：我在上海" in out and "聊完了" in out
    assert asked[1][1][-1] == ("我", "嗨，你在哪")


def test_waits_for_the_other_side_then_gives_up():
    page = Page("在吗", [""])
    r, asked = runner(page, [say("在的在的", "在吗")])
    assert "没说新的" in chat(r, page) and page.sent == ["在的在的"] and len(asked) == 1


def test_stops_when_told_to_without_sending():
    page = Page("我才十三岁")
    r, _ = runner(page, [ca.Move("我才十三岁", "", "对方像未成年")])
    assert "对方像未成年" in chat(r, page) and page.sent == []


def test_a_line_that_did_not_go_out_is_not_sent_again():
    page = Page("你好", sends=False)
    r, _ = runner(page, [say("你好你好呀", "你好"), say("再来一句")])
    assert "没发出去" in chat(r, page) and page.keys == 1


def test_nothing_is_sent_when_the_words_never_reached_the_box():
    page = Page("你好", types=False)
    r, _ = runner(page, [say("你好你好呀", "你好")])
    assert "没打进输入框" in chat(r, page) and page.keys == 0


def test_the_users_words_come_first():
    page = Page("你好")
    r, _ = runner(page, [])
    r.next_line = lambda *a, **k: r._inbox.put("别聊了") or say("嗨嗨嗨嗨")
    assert "用户插话" in chat(r, page) and page.sent == []


def test_no_usable_answer_sends_nothing():
    page = Page("你好")
    r, _ = runner(page, [])
    r.next_line = None
    real, n = page.items, iter(range(1000))
    page.items = lambda: [*real(), ("x", 20, 500, "啊" * (next(n) % 7 + 1))]
    assert "没想出" in chat(r, page) and page.sent == []


def test_misread_characters_still_count_as_the_same_line():
    assert tool.says(ca.Line("a", "右", "周末一般去爬山呀"), "周未一般去爬山呀")
    assert not tool.says(ca.Line("a", "左", "你周末干嘛"), "周末一般去爬山呀")


def ask(*answers, log=()):
    llm = Script(*[json.dumps(a, ensure_ascii=False) for a in answers])
    return ca.think(llm, Persona(max_chars=20), "随便聊",
                    [ca.Line("e1", "左", "你是机器人吗"), ca.Line("e2", "中", "输入框")], log)


def test_bad_lines_are_rewritten_or_dropped():
    ok = {"theirs": "你是机器人吗", "stop": "", "text": "你猜", "input": "e2"}
    assert ask({**ok, "text": "我是真人"}, ok).text == "你猜"
    assert ask({**ok, "text": "我是真人"}, {**ok, "text": "我是真人啊"}) is None
    assert ask({**ok, "text": "你周末去哪玩了"}, ok, log=(("我", "你周末去哪玩了呀"),)).text == "你猜"
    assert ask({**ok, "input": "e9"}, ok).input == "e2"
    assert ask({**ok, "stop": "对方走了"}).text == ""


def test_only_when_the_user_said_so():
    s = Situation(task=ORDER)
    assert _chat_along_form("chat_along", {"how": "随便", "said": "跟对方连续聊天", "rounds": 99}, s)["rounds"] == 30
    for said in ("", "直接替我聊吧"):
        with pytest.raises(Rejected):
            _chat_along_form("chat_along", {"how": "随便", "said": said}, s)


def test_a_scheduled_task_never_chats_by_itself():
    from cyber_worker.automation.agent.context import TaskState, Turn  # noqa: F401
    from cyber_worker.automation.agent.registry import get
    done = []
    turn = type("T", (), {"run": Run("r1", ORDER, unattended=True), "done": done})()
    get("chat_along").run(None, turn)
    assert "定时任务" in done[0]


def test_the_address_bar_is_never_the_chat_box():
    assert tool.is_address("输入框（已选中）：nihaostranger.com/#") and tool.is_address("输入框：https://a.com/x?b=1")
    assert not tool.is_address("输入框：") and not tool.is_address("输入框：看看这个 https://a.com/x 好玩")
    assert not tool.is_address("a.com") and not tool.is_address("输入框：说点什么…")
    page = Page("你好")
    real = page.items
    page.items = lambda: [("url", 100, 5, "输入框：nihaostranger.com/#"), *real()]
    assert [x.ref for x in tool.lines_of(page)] == ["top", "m0", "box", "btn"]


def test_chatting_one_line_at_a_time_is_pointed_out_once():
    from cyber_worker.automation.agent.guards.chatting import OneByOne
    seen, g = (("e1", "输入框"), ("e2", "发送"), ("e3", "下一步")), OneByOne()
    g.acted("type", {"text": "嗨"}, seen)
    g.acted("press_key", {"key": "Enter"}, seen)
    assert g.note() == ""
    g.acted("steps", {"list": [{"tool": "type", "args": {"text": "在吗"}}, {"tool": "click", "args": {"target": "e2"}}]}, seen)
    assert "chat_along" in g.note() and g.note() == ""
    form = OneByOne()  # 填表：打字、点下一步，不是聊天
    for _ in range(4):
        form.acted("type", {"text": "张三"}, seen)
        form.acted("click", {"target": "e3"}, seen)
    assert form.note() == ""


def test_chats_for_the_time_you_said_then_says_goodbye():
    page = Page("你好呀", [f"第{'一二三四五六七八九十'[i]}件事是这样的" for i in range(9)])
    r, _ = runner(page, [])
    texts = iter(["苹果香", "去爬山", "看电影呢", "煮面条吃", "买菜回来", "晒太阳啦", "写作业哦", "听歌中", "画画玩", "再见啦"])

    def think(how, lines, log, closing="", own=(), silent=False, **_):
        r.told.append(closing)
        r._sleep(20)
        return say("先撤啦，改天聊" if closing else next(texts))
    r.next_line = think
    run = Run("r1", ORDER)
    out = chat(r, page, run, minutes=3)
    assert "3 分钟聊满了，道过别了" in out and page.sent[-1] == "先撤啦，改天聊" and r.told.count("time") == 1
    assert 180 <= r.chat_clock() <= 230 and "小结" in out
    r._sleep(200)
    assert "已经聊满了" in chat(r, page, run, minutes=3)  # 同一件事里不会重新计时
    run.talk.append({"you": "再聊 3 分钟"})
    assert "已经聊满了" not in chat(r, page, run, minutes=3)


def test_time_goes_on_with_the_next_person_but_not_while_you_are_asked():
    run, page = Run("r1", ORDER), Page("你好呀")
    page.replies = ["拜拜啦"]
    r, _ = runner(page, [say("嗨，你好你好", "你好呀"), ca.Move("拜拜啦", "", "对方离开了"),
                         ca.Move("周六见面吗", ask="对方约周六见面")])
    assert "还剩 10.0 分钟" in chat(r, page, run, minutes=10)
    r._sleep(120)
    out = chat(r, page, run, minutes=10)
    assert "还剩 8.0 分钟" in out and "ask_user" in out and len(page.sent) == 1
    r._sleep(3000)  # 等你回话
    r.next_line = lambda *a, **k: ca.Move(stop="对方离开了")
    assert "还剩 8.0 分钟" in chat(r, page, run)


def test_stops_as_soon_as_you_answer_in_the_chat_yourself():
    page = Page("在吗")
    page.said.insert(0, ("右", "昨天说过的旧话"))
    r, _ = runner(page, [])

    def think(how, lines, log, closing="", own=(), silent=False, **_):
        r.told.append(list(own))
        if own:
            return ca.Move(mine=own[0], text="不该发")
        page.said += [("右", "我自己来说")]
        return ca.Move()
    r.next_line = think
    out = chat(r, page)
    assert r.told == [[], ["我自己来说"]] and page.sent == [] and "用户自己：我自己来说" in out


def test_the_form_takes_minutes_and_lifts_the_line_limit():
    s = Situation(task=ORDER + "聊 20 分钟")
    a = {"how": "闲聊", "said": "直接发"}
    ok = _chat_along_form("chat_along", {**a, "said": ORDER[:8], "minutes": "20", "rounds": 50}, s)
    assert ok["minutes"] == 20 and ok["rounds"] == 50
    assert _chat_along_form("chat_along", {**a, "said": ORDER[:8], "rounds": 50}, s)["rounds"] == 30
    with pytest.raises(Rejected):
        _chat_along_form("chat_along", {**a, "said": ORDER[:8], "minutes": 500}, s)


def test_speaks_first_when_nobody_does_and_time_starts_with_the_first_line():
    page = Page()
    r, _ = runner(page, [])

    def think(how, lines, log, closing="", own=(), silent=False, **_):
        return say("撤啦，回聊" if closing else "嗨，在忙啥") if silent or log else ca.Move()
    r.next_line = think
    run = Run("r1", ORDER)
    out = chat(r, page, run, minutes=3)
    assert page.sent[0] == "嗨，在忙啥" and "发了" in out and run.chat.sent >= 1
    assert run.chat.end >= 180 + tool.OPEN_WAIT


def test_a_chat_that_never_started_is_not_reported_as_done():
    page = Page()
    r, _ = runner(page, [])
    run = Run("r1", ORDER)
    out = chat(r, page, run, minutes=3)
    assert "发了 0 句" in out and "一句都没发出去" in out and "小结" not in out
    r._sleep(600)
    assert "已经聊满了" not in chat(r, page, run, minutes=3)


def test_sent_messages_that_are_text_boxes_themselves_count_as_sent():
    """有的网页（聊天机器人）发出去的每条消息也是能编辑的文字框。"""
    class Bot(Page):
        def items(self):
            rows = [(f"m{i}", ME if side == "右" else THEM, 60 + 40 * i, f"输入框：{text}" if side == "右" else text)
                    for i, (side, text) in enumerate(self.said)]
            return [*rows, ("box", 20, 900, f"输入框（多行）：{self.draft}"), ("btn", 360, 900, "发送")]

    page = Bot("你好呀", ["我在上海"])
    r, _ = runner(page, [say("嗨，你在哪呢", "你好呀"), say("上海最近冷吗", "我在上海")])
    assert "发了 2 句" in chat(r, page, rounds=2) and len(page.sent) == 2
    stuck = Bot("你好呀", sends=False)
    r, _ = runner(stuck, [say("嗨，你在哪呢", "你好呀")])
    assert "没发出去" in chat(r, stuck, rounds=2)


def test_types_again_when_the_words_did_not_go_in():
    class Busy(Page):
        lost = 1

        def items(self):
            return [*super().items()[:-2], ("box", 20, 900, f"输入框（多行，空的）{self.draft}" if not self.draft
                                            else f"输入框（多行）：{self.draft}"), ("btn", 360, 900, "发送")]

        def type_char(self, ch):
            if self.lost and ch == "呀":
                self.lost, self.draft = 0, ""
            else:
                self.draft += ch
    page = Busy("你好")
    r, _ = runner(page, [say("你好你好呀", "你好")])
    chat(r, page)
    assert page.sent == ["你好你好呀"]


def test_must_say_what_they_said_before_answering():
    lines, log = [ca.Line("e1", "左", "你好")], [("我", "嗨")]
    raw = {"theirs": "", "text": "再说一句新的"}
    assert "theirs" in ca.problem(raw, Persona(), lines, log)
    assert not ca.problem(raw, Persona(), lines, log, may_lead=True) and not ca.problem(raw, Persona(), lines, [])


def test_types_the_whole_line_again_when_keys_were_lost():
    class Drops(Page):
        lost = 1

        def items(self):
            return [*super().items()[:-2], ("box", 20, 900, f"输入框（多行）：{self.draft}"), ("btn", 360, 900, "发送")]

        def click(self, ref):
            if ref == "box":
                self.draft = ""
            super().click(ref)

        def type_char(self, ch):
            if ch == "鼓" and self.lost:
                self.lost = 0
                return
            self.draft += ch
    page = Drops("钱包自带鼓风功能")
    r, _ = runner(page, [say("那它成鼓风机了", "钱包自带鼓风功能")])
    chat(r, page)
    assert page.sent == ["那它成鼓风机了"]


def test_asks_again_when_new_words_are_there_but_it_saw_nothing():
    page = Page("你好呀", ["我在上海"])
    r, _ = runner(page, [])
    moves = [say("嗨，你在哪呢", "你好呀"), ca.Move(), say("上海最近冷吗", "我在上海")]
    seen = []

    def think(how, lines, log, fresh=(), **_):
        seen.append(list(fresh))
        return moves.pop(0) if moves else ca.Move()
    r.next_line = think
    chat(r, page, rounds=2)
    assert page.sent == ["嗨，你在哪呢", "上海最近冷吗"] and seen[1] == ["我在上海"] and r.chat_clock() < 30


def test_old_talk_on_the_page_is_not_read_again():
    log = [(who, f"第{i}句说的是这件事") for i in range(10) for who in ("对方", "我")]
    lines = [ca.Line(f"e{i}", "左", f"第{i}句说的是这件事") for i in range(10)] + [ca.Line("b", "左", "输入框（多行，空的）")]
    assert [x.ref for x in ca.recent(lines, log)] == ["e6", "e7", "e8", "e9", "b"]


def test_does_not_sound_the_same_every_time():
    log = [("我", "体检？它指甲飞了🤭"), ("对方", "哈哈"), ("我", "劝退？它得先交辞职信🤭")]
    assert ca.vary("驾照？它风一吹就飘走了🤭", log) == "它风一吹就飘走了"
    assert ca.vary("哈哈笑死", log) == "哈哈笑死" and ca.vary("你呢？", log) == "你呢？"
    raw = {"theirs": "劝退？它得先交辞职信🤭", "text": "再说一句新的"}
    assert "你自己" in ca.problem(raw, Persona(), [], log)


def test_each_way_of_chatting_adds_its_own_rules():
    plain, roast, dating = ca.rules(), ca.rules("roast"), ca.rules("dating")
    assert roast.startswith(plain) and dating.startswith(plain) and roast != dating
    assert ca.rules("别的") == plain
    log = [(who, f"第 {i} 句{who}") for i in range(ca.TOPIC_EVERY) for who in ("对方", "我")]
    me = Persona(name="小周", style="短句", max_chars=40)
    assert "带到别的事上" in ca.describe(me, "随便聊", [], log)
    fight = ca.describe(me, "骂它", [], log, style="roast")
    assert "带到别的事上" not in fight
    assert "道个别" not in ca.describe(me, "骂它", [], log, style="roast", closing="last")


def test_the_way_of_chatting_is_passed_on_and_unknown_ones_are_dropped():
    s = Situation(task="去跟豆包对骂，直接发")
    args = {"how": "骂它", "said": "去跟豆包对骂"}
    assert _chat_along_form("chat_along", {**args, "style": "roast"}, s)["style"] == "roast"
    assert "style" not in _chat_along_form("chat_along", {**args, "style": "温柔"}, s)


def test_a_label_in_the_corner_is_not_you_typing():
    page = Page("在吗")
    page.said.insert(0, ("右", "昨天说过的旧话"))
    r, _ = runner(page, [])
    real = page.items
    seen = []

    def think(how, lines, log, own=(), **_):
        seen.append(list(own))
        page.items = lambda: [*real(), ("tag", 395, 980, "助手")]  # 窗口右下角的标签
        return ca.Move(mine=own[0]) if own else ca.Move()
    r.next_line = think
    assert "用户自己" not in chat(r, page) and seen and not any(seen) and "用户原话" not in seen


def test_roast_lines_get_fresh_swear_words_and_avoid_worn_out_jokes():
    from cyber_worker.engine import chat_along as ca
    first = ca.ammo([])
    said = ["你他妈的脑子进水了", "操，脑子让驴踢了", "傻逼，说完没有"]
    later = ca.ammo(said)
    assert "操你妈" in first and "换别的：他妈的、傻逼、操" in later.replace("你他妈", "")
    assert "脑子" in later and "脑子" not in ca.ammo(said[:1])
    assert "真脏字" not in ca.describe(Persona(), "闲聊", [], [("我", "哈哈")])
    assert "真脏字" in ca.describe(Persona(), "对骂", [], [("我", "哈哈")], style="roast")
    assert ca.vary("操，你复读机啊", [("我", "操，想得美")]) == "你复读机啊"
    assert ca.vary("操，你复读机啊", [("我", "想得美")]) == "操，你复读机啊"
    assert "不许反问" in ca.ammo(["你配吗？", "你脸呢？"]) and "不许反问" not in ca.ammo(["你配吗？", "滚"])
    ways = [next(w for w in ca.WAYS if w in ca.ammo(["骂"] * n)) for n in range(len(ca.WAYS))]
    assert ways == list(ca.WAYS)


def test_a_worn_sentence_shape_is_sent_back_once():
    from cyber_worker.engine import chat_along as ca
    log = [("我", "你脑子是浆糊做的吧"), ("对方", "文明点")]
    lines = [ca.Line("e1", "左", "文明点")]
    asked = []

    class LLM:
        def chat(self, messages, **kw):
            asked.append(messages)
            text = "你嘴是借来的吧" if len(asked) == 1 else "文明你大爷，活像个收费站"
            return json.dumps({"theirs": "文明点", "text": text}, ensure_ascii=False)
    got = ca.think(LLM(), Persona(max_chars=40), "对骂", lines, log, style="roast")
    assert got.text == "文明你大爷，活像个收费站" and "刚用过" in asked[1][-1].content


SCENE = "咱俩演出戏，我演皇上，你演宫女，接着往下演，好不好"


def test_the_scene_is_agreed_before_the_play_and_takes_no_round():
    page = Page("", ["好呀，奴婢在", "皇上请用茶"])
    r, asked = runner(page, [ca.Move("", "", "", "box"), say("平身吧，给朕倒茶", "好呀，奴婢在"), say("这茶甚好", "皇上请用茶")])
    out = chat(r, page, rounds=2, scene=SCENE)
    assert page.sent == [SCENE, "平身吧，给朕倒茶", "这茶甚好"]
    assert asked[1][1][0] == ("我", SCENE) and "开场 1 句、来回 2 句" in out


def test_the_play_does_not_start_when_the_scene_did_not_go_out():
    page = Page("", sends=False)
    r, _ = runner(page, [ca.Move("", "", "", "box"), say("平身吧")])
    assert "没发出去" in chat(r, page, scene=SCENE) and page.keys == 1


def test_the_scene_is_told_to_the_writer_and_kept_short():
    text = ca.describe(Persona(), "演戏", [], [], scene=SCENE)
    assert SCENE in text and "入戏" in text and "入戏" not in ca.describe(Persona(), "聊", [], [])
    s = Situation(task=ORDER)
    base = {"how": "演戏", "said": ORDER}
    assert _chat_along_form("chat_along", {**base, "scene": SCENE}, s)["scene"] == SCENE
    assert "scene" not in _chat_along_form("chat_along", {**base, "scene": " "}, s)
    with pytest.raises(Rejected, match="太长"):
        _chat_along_form("chat_along", {**base, "scene": "演" * 300}, s)


class Boxed(Page):
    """报得出输入框的画面；misses：头几下发送没点上，字原样留在框里。"""
    misses = 0

    def items(self):
        rows = [(f"m{i}", ME if side == "右" else THEM, 60 + 40 * i, text) for i, (side, text) in enumerate(self.said)]
        return [*rows, ("box", 20, 900, f"输入框：{self.draft}"), ("btn", 360, 900, "发送")]

    def click(self, ref):
        self.sends = self.keys >= self.misses
        super().click(ref)


@pytest.mark.parametrize(("misses", "sent", "taps"), [(0, 1, 1), (1, 1, 2), (9, 0, 2)])
def test_a_tap_on_send_that_missed_is_repeated_once(misses, sent, taps):
    page = Boxed("你好呀")
    page.misses = misses
    r, _ = runner(page, [say("嗨，你在哪呢", "你好呀")])
    out = chat(r, page, rounds=1)
    assert len(page.sent) == sent and page.keys == taps and ("没发出去" in out) == (not sent)


def test_banter_is_sharp_but_never_dirty():
    lines, log = [ca.Line("e1", "左", "我不会骂人")], [("我", "你好呀")]
    text = ca.describe(Persona(), "互损", lines, log, style="banter")
    assert "不带一个脏字" in text and "真脏字" not in text and "粗口" not in ca.wit([]) and "banter" in ca.rules("banter")

    class LLM:
        def __init__(self, *said):
            self.said = list(said)

        def chat(self, messages, **kw):
            return json.dumps({"theirs": "我不会骂人", "text": self.said.pop(0)}, ensure_ascii=False)
    clean = "你这嘴比说明书还安全"
    assert ca.think(LLM("装逼呢你", clean), Persona(max_chars=40), "互损", lines, log, style="banter").text == clean
    assert ca.think(LLM("装逼呢你", "操，没劲"), Persona(max_chars=40), "互损", lines, log, style="banter") is None  # 宁可不发
    assert not ca.DIRTY.search("你操作一下，别操心，你妈妈喊你吃饭") and ca.DIRTY.search("你妈的")


def test_a_sent_line_that_lands_where_the_box_was_is_not_taken_for_unsent():
    """手机上发完键盘收起来：输入框换了编号、挪到下面，发出去的那句正好在框原来的位置。"""
    class Phone(Boxed):
        def items(self):
            rows = super().items()
            if not self.sent:
                return rows
            moved = [(r, x, 900 if t == self.sent[-1] else y, t) for r, x, y, t in rows if r not in ("box", "btn")]
            return [*moved, ("box2", 20, 960, "输入框：发消息")]
    page = Phone("你好呀")
    r, _ = runner(page, [say("嗨，你在哪呢", "你好呀")])
    assert "没发出去" not in chat(r, page, rounds=1) and page.sent == ["嗨，你在哪呢"] and page.keys == 1
