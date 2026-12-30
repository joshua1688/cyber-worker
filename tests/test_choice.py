"""选择题：拆选项、认出选的是哪项、连着选同一项学成偏好、记忆改了告诉用户。"""
from __future__ import annotations

import pytest

from cyber_worker.engine import choice
from cyber_worker.engine.memory import MemoryBook
from cyber_worker.engine.planner import Rejected, Situation, check

OPTIONS = [{"title": "视频分析", "detail": "分镜 + 每个分镜里说的话", "recommend": True}, {"title": "打开网页看看", "detail": ""}]


class Store:
    def __init__(self):
        self.data = {}

    def load(self, key=""):
        return list(self.data.get(key, []))

    def save(self, items, key=""):
        self.data[key] = list(items)

    def delete(self, key=""):
        self.data.pop(key, None)

    def names(self):
        return list(self.data)


@pytest.mark.parametrize(("reply", "want"), [
    ("1", 0), ("2", 1), ("选二", 1), ("第一个", 0), ("要第2个吧", 1), ("视频分析", 0), ("打开网页吧", 1),
    ("就视频分析的", 0), ("3", None), ("都行", None), ("先不用了", None)])
def test_pick_understands_numbers_and_names(reply, want):
    assert choice.pick(reply, OPTIONS) == want


def test_options_written_in_one_sentence_are_split():
    q, opts = choice.options_in("你发了个链接，没说要干嘛。你是想：1）打开网页看看；"
                                "还是 2）视频分析：分镜 + 每个分镜里说的话？说一声。")
    assert q == "你发了个链接，没说要干嘛。你是想"
    assert opts == [{"title": "打开网页看看", "detail": ""}, {"title": "视频分析", "detail": "分镜 + 每个分镜里说的话"}]
    assert choice.options_in("今天 1）号是周几？") == ("今天 1）号是周几？", [])


def test_clean_options_keeps_order_drops_empty_and_duplicates():
    raw = [{"title": "视频分析"}, {"title": " "}, "打开网页看看", {"title": "视频分析"}, *[{"title": f"x{i}"} for i in range(9)]]
    got = choice.clean_options(raw)
    assert [o["title"] for o in got][:2] == ["视频分析", "打开网页看看"] and len(got) == choice.MAX_OPTIONS


def test_same_choice_three_times_in_a_row_becomes_a_habit_and_can_change():
    habits = choice.Habits(Store())
    link = choice.situation_of("https://www.example.com/video/abc")
    assert link == choice.SITUATIONS["link"] and not habits.prefer(link)
    assert habits.vote(link, "视频分析") is False
    assert habits.vote(link, "视频分析") is False and habits.prefer(link) == ""   # 两次还不算
    assert habits.vote(link, "视频分析") is True and habits.prefer(link) == "视频分析"
    assert habits.vote(link, "视频分析") is False  # 已经是偏好：不再说一遍
    assert habits.vote(link, "打开网页看看") is False and habits.prefer(link) == ""
    assert habits.vote(link, "打开网页看看") is False
    assert habits.vote(link, "打开网页看看") is True and habits.prefer(link) == "打开网页看看"


def test_memory_book_reports_what_changed():
    told = []
    book = MemoryBook(Store(), on_change=told.append)
    book.apply([{"op": "add", "kind": "fact", "content": "用户住在杭州", "quote": "我住杭州"}], "我住杭州")
    line = choice.habit_line(choice.SITUATIONS["link"], "视频分析")
    book.habit(f"{choice.SITUATIONS['link']}时：", line, "2")
    book.habit(f"{choice.SITUATIONS['link']}时：", choice.habit_line(choice.SITUATIONS["link"], "打开网页看看"), "1")
    assert told[0] == [{"op": "add", "content": "用户住在杭州"}]
    assert told[1] == [{"op": "add", "content": line}]
    assert told[2][0]["op"] == "update" and told[2][0]["before"] == line
    assert len([x for x in book.lines() if x.startswith(choice.SITUATIONS["link"])]) == 1  # 换掉，不叠两条
    book.apply([{"op": "forget", "target": "#1"}], "")
    assert told[3] == [{"op": "forget", "content": "用户住在杭州"}]


LINK = "https://www.example.com/video/abc"


def test_ask_user_options_are_checked():
    asked = check({"tool": "ask_user", "args": {"question": "要哪种？", "about": "几个同名的群",
                                                 "options": [{"title": "家庭群"}, {"title": "家庭群"}, {"title": "家庭群2"}]}},
                  Situation(task="发给家庭群"))
    assert [o["title"] for o in asked.args["options"]] == ["家庭群", "家庭群2"]
    with pytest.raises(Rejected, match="至少要两项"):
        check({"tool": "ask_user", "args": {"question": "要哪种？", "options": [{"title": "家庭群"}]}}, Situation(task="x"))
    tools = ("video_download", "video_brief")
    used = check({"tool": "video_download", "args": {"url": LINK}}, Situation(task=LINK, allowed_tools=tools, habit="视频分析"))
    assert used.tool == "video_download"


def test_chat_apps_get_numbered_text_and_a_number_reply_picks_it():
    from cyber_worker.engine.notify import Notifier
    text = choice.as_text("这个链接要做什么？", OPTIONS)
    assert text.splitlines() == ["这个链接要做什么？", "1. 视频分析（推荐）：分镜 + 每个分镜里说的话", "2. 打开网页看看",
                                 "回个序号就行，直接说也可以"]
    assert choice.pick("2", OPTIONS) == 1  # 在聊天软件里回「2」：对上第二项
    sent = []
    n = Notifier(say=lambda t: ("", False))
    n.publish = lambda notice, skip="", run_id="": sent.append(notice)
    n.event("ask", {"run_id": "r1", "title": LINK, "text": "这个链接要做什么？", "options": OPTIONS})
    assert "1. 视频分析（推荐）：分镜 + 每个分镜里说的话\n2. 打开网页看看" in sent[0].text


def test_a_known_situation_is_keyed_by_the_program_not_the_models_words():
    """模型每次给的情况名都不一样（「只发了一个视频链接」「视频链接」……）：只发链接这种用程序的固定名字记，习惯才攒得起来。"""
    from cyber_worker.automation.live import LiveRunner, Run
    learned = []
    r = LiveRunner(None)
    habits = choice.Habits(Store())
    r.chose = lambda about, title, said: habits.vote(about, title) and learned.append(about)
    for about in ("只发了一个视频链接", "视频链接，没说要干什么", "一个链接"):
        run = Run("r", LINK)
        r._picked(run, "要哪种？", OPTIONS, "1", choice.situation_of(run.text) or about)
        r._end(run, "done")
    assert learned == [choice.SITUATIONS["link"]] and habits.prefer(choice.SITUATIONS["link"]) == "视频分析"


def test_a_habit_the_user_overrules_is_dropped_and_asked_again():
    from cyber_worker.engine.memory import InMemoryStore, MemoryBook

    habits, link = choice.Habits(Store()), choice.SITUATIONS["link"]
    assert habits.overrule(link, "只下载就行") == ""  # 还没有偏好：什么都不做
    habits.vote(link, "视频分析")
    habits.vote(link, "视频分析")
    habits.vote(link, "只下载")
    habits.vote(link, "视频分析")
    habits.vote(link, "视频分析")
    habits.vote(link, "视频分析")
    assert habits.prefer(link) == "视频分析"
    assert habits.overrule(link, "只下载") == "视频分析" and habits.prefer(link) == ""
    habits.vote(link, "只下载")
    habits.vote(link, "只下载")
    assert habits.prefer(link) == "只下载"  # 改的那次算选了「只下载」
    assert habits.overrule(link, "停") == "只下载" and habits.prefer(link) == ""
    habits.vote(link, "视频分析")
    assert habits.prefer(link) == ""  # 「改过」不算哪一项：要重新连着选三次

    changes = []
    book = MemoryBook(InMemoryStore(), on_change=changes.extend)
    book.habit(f"{link}时：", f"{link}时：用户要「视频分析」", "1")
    assert book.unhabit(f"{link}时：")["op"] == "forget" and book.lines() == () and changes[-1]["op"] == "forget"
    assert book.unhabit(f"{link}时：") is None


def test_words_while_a_habit_runs_reach_the_overrule_hook():
    from cyber_worker.automation.live import LiveRunner, Run

    r, got = LiveRunner(None), []
    r.overruled = lambda about, said: got.append((about, said))
    run = Run("r1", "https://www.bilibili.com/video/BV1x/")
    run.talk.append({"you": "只下载就行", "answer": False})
    r._end(run, "done")
    assert got == [(choice.SITUATIONS["link"], "只下载就行")]
    quiet = Run("r2", "https://www.bilibili.com/video/BV1x/")
    r._end(quiet, "done")
    assert len(got) == 1  # 没改：不动偏好


def test_a_habit_whose_memory_line_was_deleted_no_longer_counts():
    habits, link = choice.Habits(Store()), choice.SITUATIONS["link"]
    for _ in range(choice.LEARN_AFTER):
        habits.vote(link, "视频分析")
    line = choice.habit_line(link, "视频分析")
    assert habits.held(link, [line]) == "视频分析"
    assert habits.held(link, ["别的记忆"]) == ""          # 记忆里那句删了：不算偏好，还要问
    habits.vote(link, "视频分析")
    assert habits.prefer(link) == ""                       # 选择记录一起清了：一次不会马上又记回来


def test_a_delete_confirm_recommends_neither_side():
    confirm = [{"title": "删除", "detail": "", "danger": True}, {"title": "算了", "detail": ""}]
    assert choice.recommends(confirm) is None
    sure = choice.clean_options([{"title": "视频分析"}, {"title": "只下载", "recommend": True}])
    assert choice.recommends(sure) == 1 and "只下载（推荐）" in choice.as_text("要哪种？", sure)
    even = choice.clean_options([{"title": "前一个"}, {"title": "后一个"}])
    assert choice.recommends(even) is None and "推荐" not in choice.as_text("要哪个？", even)   # 一半一半：不推荐
    assert "（推荐）" not in choice.as_text("删掉吗？", confirm)


def test_an_option_can_carry_a_layout_sketch():
    from cyber_worker.engine.choice import clean_options
    got = clean_options([{"title": "一行一个", "preview": "rows"}, {"title": "瀑布流", "preview": "masonry"}])
    assert got[0]["preview"] == "rows" and "preview" not in got[1]   # 只认页面画得出来的几种


def test_typed_words_never_count_as_pressing_delete():
    confirm = [{"title": "删除", "detail": "", "danger": True}, {"title": "算了", "detail": ""}]
    assert choice.pick("只删除第二个。", confirm) is None      # 说了别的：交给模型，不当成点了「删除」
    assert choice.pick("删除", confirm) == 0 and choice.pick("2", confirm) == 1
    assert choice.by_number("第二个") and not choice.by_number("只删除第二个")


QUESTIONS = [
    {"header": "怎么处理", "question": "这个链接要怎么处理？",
     "options": [{"title": "下载视频", "recommend": True}, {"title": "打开网页看看"}]},
    {"header": "下完以后", "question": "下好以后要分析吗？", "show_if": {"question": 1, "answer": "下载视频"},
     "options": [{"title": "只下载"}, {"title": "下载并分析"}]},
]


def test_questions_follow_earlier_answers():
    qs = choice.clean_questions(QUESTIONS)
    assert qs[1]["show_if"] == {"question": 0, "answer": "下载视频"}
    assert choice.pick_many("下载视频 · 下载并分析", qs) == [0, 1]
    assert choice.answer_text(qs, [0, 1]) == "怎么处理：下载视频；下完以后：下载并分析"
    assert choice.pick_many("打开网页看看", qs) == [1, None]  # 第 2 题用不着
    assert choice.answers_all("打开网页看看", qs) and choice.answers_all("1 2", qs)
    assert not choice.answers_all("下载视频", qs)  # 第 2 题还要答
    assert choice.answer_text(qs, [1, None]) == "怎么处理：打开网页看看"
    assert "第 1 题选了「下载视频」才答" in choice.questions_text("", qs)


def test_bad_questions_say_what_is_wrong():
    with pytest.raises(choice.QuestionError, match=r"show_if\.answer"):
        choice.clean_questions([QUESTIONS[0], {**QUESTIONS[1], "show_if": {"question": 1, "answer": "看直播"}}])
    with pytest.raises(choice.QuestionError, match="前面某一题"):
        choice.clean_questions([QUESTIONS[1]])
    with pytest.raises(choice.QuestionError, match="至少两项"):
        choice.clean_questions([{"header": "a", "question": "问？", "options": [{"title": "一"}]}])


def test_ask_user_with_questions():
    args = {"question": "", "about": "只发来链接", "questions": QUESTIONS}
    d = check({"tool": "ask_user", "args": args}, Situation(task="https://example.com/v/1"))
    assert len(d.args["questions"]) == 2 and "options" not in d.args and d.args["question"]
    one = check({"tool": "ask_user", "args": {"question": "", "questions": QUESTIONS[:1]}}, Situation(task="https://example.com/v/1"))
    assert one.args["options"][0]["title"] == "下载视频" and "questions" not in one.args  # 只一道：平常的选择题
    with pytest.raises(Rejected, match="show_if"):
        check({"tool": "ask_user", "args": {"question": "", "questions": [QUESTIONS[1]]}}, Situation(task="x"))


def test_habits_per_question():
    habits = choice.Habits(Store())
    link = choice.SITUATIONS["link"]
    for _ in range(choice.LEARN_AFTER):
        habits.vote(choice.question_key(link, "怎么处理"), "下载视频")
    key = choice.question_key(link, "怎么处理")
    memory = [choice.habit_line(key, "下载视频")]
    assert habits.keys(link) == [key]
    assert habits.held_all(link, memory) == "问「怎么处理」：下载视频"
    assert habits.held_all(link, []) == ""  # 记忆里那句删了：作废
