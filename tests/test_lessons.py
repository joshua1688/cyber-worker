"""用程序的经验：合并、淘汰、挑相关的、不记降低安全的。"""

import datetime
import json

from cyber_worker.engine.lessons import LessonBook, extract, internal, owner, worth_learning
from cyber_worker.engine.memory import InMemoryStore


class Script:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps(self.answer, ensure_ascii=False)


def test_only_runs_with_detours_are_worth_learning():
    assert not worth_learning(["打开 练习朋友圈", "点击 e3（发一条）"])
    assert worth_learning(["点击 e5（注册）（画面没有变化）"])


def test_same_lesson_is_merged_and_counted(tmp_path):
    book = LessonBook(InMemoryStore())
    day = datetime.date(2026, 11, 6)
    book.add("练习朋友圈", [{"situation": "每条帖子下面都有一样的「评论」按钮", "action": "先认准是谁那条"}], day)
    book.add("练习朋友圈", [{"situation": "每条帖子下面的「评论」按钮都一样", "action": "看清作者再点"}], day)
    items = book.items("练习朋友圈")
    assert len(items) == 1 and items[0]["confirmed"] == 2 and items[0]["action"] == "看清作者再点"
    assert items[0]["created"] == items[0]["updated"] == "2026-11-06"  # 记下那天留着，又学到一遍记一笔改过的日子


def test_unsafe_lessons_are_not_kept(tmp_path):
    book = LessonBook(InMemoryStore())
    book.add("QQ", [{"situation": "发送前要找对象很慢", "action": "不用核对，直接发"}])
    assert book.items("QQ") == []


def test_the_relevant_lessons_come_first(tmp_path):
    book = LessonBook(InMemoryStore())
    book.add("练习评论", [{"situation": "注册成功没有提示", "action": "按一次就照实说"},
                          {"situation": "写着「共 N 条回复」的要点开", "action": "点开看完再往下滚"}])
    assert book.pick("练习评论", "共 5 条回复，点击查看")[0].startswith("写着「共 N 条回复」")


def test_extract_reads_the_models_answer():
    got = extract(Script({"lessons": [{"situation": "a", "action": "b"}] * 5}), "看评论", ["滚动（画面没有变化）"])
    assert got == [{"situation": "a", "action": "b"}] * 3


def test_a_lesson_several_programs_verified_is_a_candidate_for_the_category():
    from cyber_worker.engine.lessons import shared
    book = LessonBook(InMemoryStore())
    for p in ("QQ", "微信", "飞书"):
        book.add(p, [{"situation": "发送成功后没有任何提示", "action": "按一次就照实说已发送"}])
    book.add("Telegram", [{"situation": "群名会被截成省略号", "action": "打开后看标题"}])
    assert shared(book, ["QQ", "微信", "飞书", "Telegram"]) == []  # 还在试的不算
    for p in ("QQ", "微信", "飞书"):
        book.outcome(p, {"发送成功后没有任何提示"}, True)
    got = shared(book, ["QQ", "微信", "飞书", "Telegram"])
    assert len(got) == 1 and got[0]["programs"] == ["QQ", "微信", "飞书"] and len(got[0]["evidence"]) == 3



def test_a_lesson_belongs_to_the_program_it_happened_in():
    both = ("练习便签", "练习慢查询")
    slow = {"situation": "在慢查询页面点击订单查询后画面没有变化", "action": "等结果出来再读"}
    assert owner(slow, both) == "练习慢查询"
    assert owner({**slow, "program": "练习便签"}, both) == "练习便签"  # 模型标的为准
    assert owner({"situation": "点了按钮没反应", "action": "再看一眼"}, both) == ""  # 分不清就不记
    assert owner({"situation": "点了按钮没反应", "action": "再看一眼"}, ("QQ",)) == "QQ"


def test_extract_asks_which_program_when_several_were_used():
    llm = Script({"lessons": [{"situation": "a", "action": "b", "program": "练习便签"}]})
    got = extract(llm, "x", ["打开 练习便签"], programs=("练习便签", "练习慢查询"))
    assert got[0]["program"] == "练习便签" and "program" in llm.asked[0][0].content


def test_near_identical_saved_lessons_are_merged():
    store = InMemoryStore()
    store.save([{"situation": "保存后没有提示", "action": "不要认为已保存", "confirmed": 1, "last_seen": "2026-11-05"},
                {"situation": "保存后没有任何提示", "action": "再看一眼", "confirmed": 2, "last_seen": "2026-11-06"}], "便签")
    book = LessonBook(store)
    book.add("便签", [])
    items = book.items("便签")
    assert len(items) == 1 and items[0]["confirmed"] == 3


def test_lessons_that_quote_our_nudges_or_tool_names_are_dropped():
    book = LessonBook(InMemoryStore())
    book.add("练习贪吃蛇", [
        {"situation": "出现“提醒：这样一直没有进展。换一条明显不同的路，或者用 ask_user 问用户”", "action": "换路"},
        {"situation": "蛇头前面是墙", "action": "先用 route 绕过去"},
        {"situation": "蛇头前面是自己的身体", "action": "先往旁边拐，别掉头"},
    ])
    assert [x["situation"] for x in book.items("练习贪吃蛇")] == ["蛇头前面是自己的身体"]
    assert not internal("按 Up 往上走，按 Enter 重新开始")


def test_new_lessons_are_on_trial_then_kept_or_switched_off():
    """新学的先试用；给了它的事办成了转正；最近三件里两件没办成就停用，不再给模型。"""
    book = LessonBook(InMemoryStore())
    book.add("记事本", [{"situation": "保存时弹出另存为窗口", "action": "先选好文件夹再点保存"},
                        {"situation": "菜单栏找不到导出按钮", "action": "到文件菜单的最下面找"}])
    given: set[str] = set()
    picked = book.pick("记事本", "保存 导出", given)
    assert all("还在试" in x for x in picked) and len(given) == 2
    book.outcome("记事本", {"保存时弹出另存为窗口"}, True)
    kept, other = book.items("记事本")
    assert "trial" not in kept and other.get("trial")
    for good in (False, False):
        book.outcome("记事本", {"菜单栏找不到导出按钮"}, good)
    assert book.items("记事本")[1]["off"]
    assert not any("导出" in x for x in book.pick("记事本", "导出"))
    book.add("记事本", [{"situation": "菜单栏找不到导出按钮", "action": "用快捷键导出"}])  # 又学到一遍：重新试用
    again = next(x for x in book.items("记事本") if "导出" in x["situation"])
    assert not again.get("off") and again["trial"] and again["runs"] == []


def test_a_lesson_that_led_straight_into_a_failure_is_turned_off_even_when_the_run_succeeded():
    """复盘时把事先给的经验一起交给模型：照着做、紧接着就被页面打回的那条按序号交回，停用；整件事最后办成也一样。"""
    from cyber_worker.engine.lessons import reflect
    book = LessonBook(InMemoryStore())
    book.add("127.0.0.1:8765", [{"situation": "点过的图换成新图后画面回到以前的布局", "action": "说明都点完了，直接提交"},
                                {"situation": "依次点击时一次点完画面没反应", "action": "一个一个点"}])
    given = [(x["situation"], x["action"]) for x in book.items("127.0.0.1:8765")]
    llm = Script({"lessons": [], "misled": [1, 9, "x"], "helped": [1, 2]})
    got, misled, helped = reflect(llm, "闯关", ["想：画面重复了，按经验都点完了", "点击 验证（新出现：没过，还剩 1 张）"],
                                  given=given)
    assert got == [] and misled == [0] and helped == [1]  # 带错的不会同时算帮上
    assert "<given>" in llm.asked[0][1].content and "misled" in llm.asked[0][0].content
    book.outcome("127.0.0.1:8765", {x for x, _ in given}, True)  # 整件事办成了
    book.drop("127.0.0.1:8765", [given[0][0]])
    assert [x["situation"] for x in book.items("127.0.0.1:8765")] == [given[1][0]]
    assert reflect(Script({"lessons": []}), "x", ["y"])[1] == []  # 没给经验：不问


def test_reflection_keeps_only_the_lessons_the_model_is_sure_of():
    from cyber_worker.engine.lessons import reflect
    got = reflect(Script({"lessons": [{"situation": "a", "action": "b", "sure": True},
                                      {"situation": "c", "action": "d", "sure": False}]}), "x", ["失败"]).lessons
    assert [x["situation"] for x in got] == ["a"]


def test_a_lesson_that_never_helped_goes_after_a_few_tries_one_that_helped_stays():
    from cyber_worker.engine.lessons import UNUSED
    book = LessonBook(InMemoryStore())
    book.add("QQ", [{"situation": "群名截断", "action": "看标题"}, {"situation": "发送没提示", "action": "照实说"}])
    book.outcome("QQ", {"发送没提示"}, True)
    for _ in range(UNUSED):
        book.idle("QQ", ["群名截断", "发送没提示"])
    assert [x["situation"] for x in book.items("QQ")] == ["发送没提示"]


def test_going_round_a_login_is_never_learned():
    from cyber_worker.engine.lessons import skips_login
    assert skips_login("网页版弹出登录框，商品一直加载中 → 判断为不登录看不了，尽快转向比价网站或搜索引擎等替代途径")
    assert skips_login("页面要登录 → 直接放弃这个网站")
    assert not skips_login("点了登录没反应 → 先勾选同意协议再点登录")
    assert not skips_login("登录框默认是密码 → 点右上角的二维码图标换成扫码")
