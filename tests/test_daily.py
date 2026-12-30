"""每日小任务：第 1 个总是追更找片、当天固定、隔几天不重复、条件不满足不出、不会往外发；做成才打勾。"""
import datetime
import itertools
import random
import re
from pathlib import Path

from cyber_worker.automation.io.android import adb
from cyber_worker.engine import daily_audience as da
from cyber_worker.engine.daily import BY_ID, DOING, DONE, JUDGE_WAIT, TASKS, TODO, Daily, Facts, worded
from cyber_worker.engine.daily_audience import fits, from_persona
from cyber_worker.engine.voice import platforms
from cyber_worker.studio.routes import desktop
from cyber_worker.studio.wiring.daily import device_kind, following

HOT = {"updating": ("云初令", "剧乙", "剧丙"), "tv": ("云初令", "剧丁"), "movie": ("泥面人", "片甲"), "anime": ("番一",)}
FULL = Facts(("海贼王", "牧神记"), HOT, frozenset({"video"}))


class Store:
    def __init__(self):
        self.rows = []

    def load(self, key=""):
        return self.rows

    def save(self, items, key=""):
        self.rows = [dict(i) for i in items]


class Clock:
    day = datetime.date(2026, 12, 16)
    t = 1000.0


def book(facts=FULL, store=None, rng=lambda: 1.0):
    c = Clock()
    return Daily(store or Store(), lambda: facts, today=lambda: c.day, clock=lambda: c.t, rng=rng), c


OUTWARD = {"post3", "moments", "note", "timed", "wingman", "reply"}  # 要往外发的


def test_one_click_tasks_never_send_and_outward_ones_ask_first():
    for t in TASKS:
        if t.id == "star":  # 唯一的例外：给本项目点赞，照自带的工作流做
            assert t.workflow == "给本项目点个赞"
            continue
        if t.id in OUTWARD:  # 用户补全那句话才开始；写明先给他看，直接发的那条路就不会走
            assert t.ask and "先给我看" in t.say and not platforms.ordered(t.say + "抖音 朋友圈 小红书", "抖音"), t.id
            continue
        for text in (t.title, t.say):
            plain = text.replace("只比价不下单", "").replace("不下载", "").replace("下载文件夹", "")
            if t.id in ("grab", "top10", "drama"):  # 用户自己贴链接
                assert t.ask
                plain = plain.replace("下载", "")
            sends = r"发给|发送|发到|发个|发帖|回复他|评论一下|点赞|关注一下|下单|付款|买下|充值|删|下载"
            assert not re.search(sends, plain), (t.id, text)
    assert len(BY_ID) == len(TASKS) and set(BY_ID) >= OUTWARD


def test_every_icon_is_drawn():
    js = (Path(desktop.__file__).parent.parent / "cover/desktop/app.js").read_text(encoding="utf-8")
    assert all(re.search(rf"\b{t.icon}: \"M", js) for t in TASKS)


def test_same_day_is_fixed_and_the_first_is_always_about_shows():
    store = Store()
    d, c = book(store=store)
    first = d.items()
    assert [BY_ID[x["id"]].slot for x in first] == [0, 1, 2]
    assert first[0]["id"] == "following" and "《海贼王》" in first[0]["say"]
    assert d.items() == first
    assert Daily(store, lambda: Facts(), today=lambda: c.day).items() == first  # 重启还是这三个


def test_next_days_do_not_repeat():
    d, c = book()
    seen = []
    for _ in range(4):
        got = d.items()
        assert BY_ID[got[0]["id"]].slot == 0 and len(got) == 3
        seen.append([x["title"] for x in got])
        c.day += datetime.timedelta(days=1)
    for a, b in itertools.pairwise(seen):
        assert not (set(a) & set(b)) - {BY_ID["star"].title}
    firsts = [s[0] for s in seen]
    assert len(set(firsts)) == 4


def test_unmet_conditions_are_left_out():
    d, c = book(Facts())
    for _ in range(6):
        for x in d.items():
            assert not BY_ID[x["id"]].needs and not BY_ID[x["id"]].kinds and "{" not in x["title"] + x["say"]
        c.day += datetime.timedelta(days=1)


def test_swap_keeps_only_what_is_running():
    d, _ = book()
    before = d.items()
    d.begin(0, "r1")
    assert d.swap()
    after = d.items()
    assert after[0]["title"] == before[0]["title"] and after[0]["status"] == DOING
    assert after[1]["id"] != before[1]["id"] and after[2]["id"] != before[2]["id"]
    for _ in range(12):  # 轮完了从头再来，不会换没了
        assert d.swap() and len(d.items()) == 3


def test_done_only_when_really_done():
    d, c = book()
    say = d.items()[0]["say"]
    d.begin(0, "r1")
    d.ended("r1", "failed", True)
    assert d.items()[0]["status"] == TODO
    d.begin(0, "r2")
    d.ended("r2", "done", True)  # 交差了，还没判过
    assert d.items()[0]["status"] == DOING
    c.t += JUDGE_WAIT + 1
    assert d.items()[0]["status"] == TODO  # 一直没有判成：能再点
    d.begin(0, "r3")
    d.earned(say, ["web_search"], 21)
    d.ended("r3", "done", True)
    got = d.items()[0]
    assert got["status"] == DONE and got["xp"] == 21


def test_tasks_that_need_input_count_when_the_matching_thing_is_done():
    d, _ = book()
    while d.items()[1]["id"] != "digest":
        d.swap()
    x = d.items()[1]
    assert x["ask"]
    d.begin(1)
    assert d.items()[1]["status"] == TODO  # 只是打开了网页，还没开始
    d.earned("今天天气怎么样", ["web_search"], 5)
    assert d.items()[1]["status"] == TODO
    d.earned(x["say"] + "https://example.com/v", ["video_brief"], 30)
    assert d.items()[1]["status"] == DONE


def test_private_downloads_never_become_titles():
    down = ["海贼王", "私人短片", "云初令"]
    got = following(["海贼王更新到第几集了", "《牧神记》最新一集讲了什么"], down, HOT)
    assert got == ("海贼王", "牧神记", "云初令")
    assert following([], down, {}) == ()


def days_with_star(d, c, n):
    got = []
    for _ in range(n):
        items = d.items()
        assert len(items) == 3 and all(x["id"] != "star" for x in items[:2])
        got.append(items[2]["id"] == "star")
        c.day += datetime.timedelta(days=1)
    return got


def test_star_is_last_and_shows_every_day_until_done():
    d, c = book()
    assert all(days_with_star(d, c, 9))
    assert d.swap() and d.items()[2]["id"] != "star"  # 换一批照样能换走，明天再出


def test_star_comes_back_after_failing_and_never_after_success():
    d, c = book()
    d.items()
    d.begin(2, "r1")
    d.ended("r1", "failed", True)  # 没登录
    assert d.items()[2]["status"] == TODO
    d.begin(2, "r2")
    d.ended("r2", "done", True)
    assert d.items()[2]["status"] == DONE
    d.earned(BY_ID["star"].say, [], 9)
    assert d.items()[2]["xp"] == 9
    c.day += datetime.timedelta(days=1)
    assert not any(days_with_star(d, c, 9))
    for _ in range(8):
        d.swap()
        assert d.items()[2]["id"] != "star"


def test_starring_from_the_assistant_window_also_counts():
    d, c = book()
    assert d.swap() and d.items()[2]["id"] != "star"
    d.earned(BY_ID["star"].say, [], 9)
    c.day += datetime.timedelta(days=1)
    assert not any(days_with_star(d, c, 6))


def test_a_task_taken_out_of_the_library_is_replaced_today():
    store = Store()
    d, c = book(store=store)
    d.items()
    store.rows[0]["items"][2].update(id="news", title="今天的大新闻，讲 3 条")
    again = Daily(store, lambda: FULL, today=lambda: c.day, clock=lambda: c.t)
    assert again.items()[2]["id"] in BY_ID


def test_a_one_time_task_is_gone_after_it_is_done():
    d, c = book()
    for _ in range(20):
        if d.items()[0]["id"] == "notify":
            break
        c.day += datetime.timedelta(days=1)
    d.earned(d.items()[0]["say"], ["app_do"], 5)
    assert d.items()[0]["status"] == DONE
    for _ in range(15):
        c.day += datetime.timedelta(days=1)
        assert d.items()[0]["id"] != "notify"


def test_swapping_goes_through_many_before_repeating():
    d, _ = book()
    seen = [d.items()]
    while d.swap() and d.items()[1]["id"] not in [x[1]["id"] for x in seen]:
        seen.append(d.items())
    assert len(seen) == sum(t.slot == 1 for t in TASKS)


def test_any_five_batches_in_a_row_are_all_different():
    """全轮过一遍以后也一样：不在两三组里来回转。"""
    d, _ = book()
    rounds = []
    for _ in range(40):
        rounds.append([x["id"] for x in d.items()])
        assert d.swap()
    for i in range(len(rounds) - 4):
        for row in range(3):
            assert len({r[row] for r in rounds[i:i + 5]}) == 5, (i, row)


def test_done_ones_are_swapped_away_for_the_day():
    d, _ = book()
    for _ in range(3):
        x = d.items()[1]
        d.earned(x["say"] + ("https://example.com/v" if x["ask"] else ""), [], 10)
        assert d.items()[1]["status"] == DONE
        for _ in range(12):
            assert d.swap() and d.items()[1]["id"] != x["id"]  # 今天不再出


def test_titles_fit_one_line():
    for t in TASKS:
        shown = [worded(x, "", short=True).replace("{片名}", "") for x in (t.title, t.hint)]
        wide = [sum(1 if ord(c) > 0x2e80 else .6 for c in x) for x in shown]
        assert wide[0] <= 14 and wide[1] <= 15, t.id


def test_a_day_saved_without_the_done_list_keeps_its_done_one():
    store = Store()
    d, c = book(store=store)
    d.earned(d.items()[0]["say"], [], 20)
    done = d.items()[0]["id"]
    del store.rows[0]["done"]
    again = Daily(store, lambda: FULL, today=lambda: c.day, clock=lambda: c.t)
    for _ in range(12):
        assert again.swap() and again.items()[0]["id"] != done


def test_every_task_gets_its_turn_without_swapping():
    seen = set()
    for following_ in (FULL.following, ()):  # 有在追的查在追的，没有才查热门的
        d, c = book(Facts(following_, HOT, frozenset({"video"})))
        d.earned(BY_ID["star"].say, [], 9)
        got = set()
        for _ in range(max(sum(x.slot == s for x in TASKS) for s in range(3)) + 10):  # 一天一个，够轮一遍
            got |= {x["id"] for x in d.items()}
            c.day += datetime.timedelta(days=1)
        assert not {"update", "following"} <= got
        seen |= got
    assert seen >= set(BY_ID) - {"star"}


def test_phone_tasks_show_without_a_phone():
    d, _ = book(Facts())
    seen = []
    for _ in range(len(TASKS)):
        seen += [x["id"] for x in d.items() if x["device"]]
        d.swap()
    assert set(seen) == {t.id for t in TASKS if t.device}


def test_device_tasks_name_the_connected_kind():
    kind = {"now": ""}
    c = Clock()
    d = Daily(Store(), lambda: Facts(), today=lambda: c.day, clock=lambda: c.t, rng=lambda: 1.0, device=lambda: kind["now"])
    while not (x := d.items()[2])["device"] or x["ask"]:
        assert d.swap()
    assert "手机或平板" in x["say"] and "{" not in x["title"] + x["hint"] + x["say"]
    kind["now"] = "平板"
    x = d.items()[2]
    assert "平板" in x["say"] and "手机" not in x["title"] + x["hint"] + x["say"]
    d.begin(2, "r1")
    kind["now"] = ""  # 做的时候拔掉了，做成照样算
    d.earned(x["say"], ["read_all"], 9)
    assert d.items()[2]["status"] == DONE


def test_device_kind_comes_from_what_is_connected(monkeypatch):
    assert device_kind("") == "" and device_kind("平板（vivo Pad3 Pro）") == "平板"
    assert device_kind("手机（A）、手机（B）") == "手机"
    monkeypatch.setattr(adb, "chosen", lambda: "")
    assert device_kind("手机（A）、平板（B）") == ""
    monkeypatch.setattr(adb, "chosen", lambda: "s2")
    monkeypatch.setattr(adb, "connected_device", lambda: ("平板", "B"))
    assert device_kind("手机（A）、平板（B）") == "平板"


def test_star_repeats_by_chance_while_the_rest_stay_different():
    d, _ = book(rng=random.Random(7).random)
    batches = []
    for _ in range(60):
        batches.append([x["id"] for x in d.items()])
        assert d.swap()
    stars = [n for n, b in enumerate(batches) if b[2] == "star"]
    assert 8 <= len(stars) <= 25  # 约四批里一次
    assert all(b - a > 1 for a, b in itertools.pairwise(stars))  # 换了一定不一样
    for n in range(len(batches) - 4):
        third = [b[2] for b in batches[n:n + 5] if b[2] != "star"]
        assert len(set(third)) == len(third)


def test_star_never_comes_back_by_chance_once_done():
    d, _ = book(rng=lambda: 0.0)
    d.items()
    assert d.swap() and d.items()[2]["id"] != "star"
    assert d.swap() and d.items()[2]["id"] == "star"
    d.begin(2, "r1")
    d.ended("r1", "done", True)
    for _ in range(12):
        assert d.swap() and d.items()[2]["id"] != "star"


def test_a_task_moved_to_another_row_does_not_drag_the_row_along():
    store = Store()
    d, c = book(store=store)
    d.items()
    store.rows[0]["items"][2].update(id="bili", title="旧文案")  # 现在是第 1 个位置的
    again = Daily(store, lambda: FULL, today=lambda: c.day, clock=lambda: c.t, rng=lambda: 1.0)
    for _ in range(6):
        assert [BY_ID[x["id"]].slot for x in again.items()] == [0, 1, 2]
        again.swap()


def test_new_wording_shows_on_todays_tasks_at_once():
    store = Store()
    d, c = book(store=store)
    first = d.items()[0]
    store.rows[0]["items"][0].update(title="旧文案", hint="旧的")
    got = Daily(store, lambda: FULL, today=lambda: c.day, clock=lambda: c.t).items()[0]
    assert (got["title"], got["hint"]) == (first["title"], first["hint"])


def test_recommendations_follow_the_persona():
    man = from_persona({"gender": "男", "age": "18–24", "likes": ["美女"], "humor": 9})
    woman = from_persona({"gender": "女", "age": "25–34", "noTopics": ["前任", "催婚"], "humor": 5})
    kid = from_persona({"gender": "男", "age": "18 岁以下"})
    able = {n: {t.id for t in TASKS if fits(t.id, a)} for n, a in
            {"man": man, "woman": woman, "kid": kid, "any": from_persona({"gender": "不想说"})}.items()}
    assert able["any"] == set(BY_ID)
    for_men, for_women = ({i for i, g in da.FOR.items() if g == x} for x in ("男", "女"))
    assert for_men <= able["man"] and not for_women & able["man"]
    assert for_women <= able["woman"] and not (for_men | {"ex", "relatives"}) & able["woman"]
    assert "parents" in able["woman"] and "parents" not in able["man"]
    assert not {"todo", "marry", "beauty", "duel"} & able["kid"]
    d, _ = book(Facts(FULL.following, HOT, frozenset({"video"}), man))
    d.items()
    assert d.swap() and d.items()[2]["id"] == "beauty"  # 对胃口的最先出
    for _ in range(40):
        d.swap()
        assert all(x["id"] in able["man"] for x in d.items())


def test_only_parents_get_the_tasks_about_children():
    young, old = (from_persona({"age": a, "kids": k}) for a, k in (("18–24", "有"), ("35–44", "没有")))
    assert all(fits(i, young) and not fits(i, old) for i in da.KIDS)
    assert fits("birth", old) and not fits("birth", from_persona({"noTopics": ["催生"]}))
    unsaid = from_persona({"age": "35–44"})
    assert fits("gaokao", unsaid) and da.score("gaokao", young) > da.score("ex", young)


def test_the_audience_tables_only_name_real_tasks():
    traits = [ids for pair in da.TRAITS.values() for ids in pair]
    for ids in (da.FOR, da.AGE_ONLY, da.AVOID, da.LIKES, da.KIDS, *da.PRIME.values(), *traits):
        assert set(ids) <= set(BY_ID)
    for age, ids in da.PRIME.items():  # 说最用得上的，就得推得到
        assert all(age in da.AGE_ONLY.get(i, da.AGES) for i in ids), age


def _first(persona, n=8):
    a = from_persona(persona)
    return sorted((t.id for t in TASKS if fits(t.id, a)), key=lambda i: -da.score(i, a))[:n]


def test_age_and_character_change_what_comes_first():
    student, parent, elder = (set(_first({"gender": "女", "age": x})) for x in ("18–24", "35–44", "45 岁以上"))
    assert len(student & parent) <= 2 and len(student & elder) <= 2
    assert not fits("birth", from_persona({"age": "18–24"})) and not fits("rank", from_persona({"age": "45 岁以上"}))
    hot, calm = (from_persona({"age": "25–34", "temper": n}) for n in (9, 2))
    assert da.score("resign", hot) > da.score("resign", calm) and da.score("weekend", calm) > da.score("weekend", hot)
    busy, lazy = (from_persona({"grit": n}) for n in (9, 2))
    assert da.score("report", busy) > da.score("report", lazy) and da.score("takeout", lazy) > da.score("takeout", busy)


def test_everyone_has_enough_to_swap_through():
    for gender, age in itertools.product(("男", "女"), da.AGES):
        a = from_persona({"gender": gender, "age": age, "noTopics": ["前任", "身材外貌", "八卦"]})
        for slot in range(3):
            assert sum(t.slot == slot and not t.needs and fits(t.id, a) for t in TASKS) >= 10, (gender, age, slot)


def test_what_you_do_not_read_is_not_offered_but_mixed_lists_are():
    a = from_persona({"skips": ["八卦"]})
    assert not fits("gossip", a) and fits("trending", a) and fits("feed", a)  # 热搜、朋友圈什么都有：看的时候再避开


def test_star_chasing_is_not_offered_to_men():
    assert not fits("person", from_persona({"gender": "男"}))
    assert fits("person", from_persona({"gender": "女"})) and fits("person", from_persona({}))  # 没写性别的不筛


def test_what_does_not_suit_you_leaves_todays_list_at_once():
    who = {"now": from_persona({})}
    d = Daily(Store(), lambda: Facts(who=who["now"], have=frozenset({"video"})),
              today=lambda: datetime.date(2026, 12, 23))
    d.items()
    d._state["items"][1].update(id="person", status=TODO)
    d._state["today"] = [t.id for t in TASKS]  # 今天换过很多批，每个都出过了：照样换得掉
    who["now"] = from_persona({"gender": "男"})
    got = d.items()
    assert got[1]["id"] != "person" and fits(got[1]["id"], who["now"]) and len(got) == 3


def test_tasks_whose_app_is_not_on_the_phone_are_not_offered():
    phone = frozenset({"com.tencent.mm"})
    d, _ = book(Facts(("海贼王", "牧神记"), HOT, frozenset({"video"}), installed=phone))
    seen = {x["id"] for _ in range(60) for x in (d.swap(), d.items())[1]}
    assert "spend" in seen and not seen & {"scroll", "algorithm", "bargain", "parcels", "takeout"}


def test_a_task_already_listed_says_which_app_to_install():
    c = Clock()
    has = {"now": None}
    d = Daily(Store(), lambda: Facts(), today=lambda: c.day, clock=lambda: c.t, rng=lambda: 1.0, device=lambda: "手机",
              installed=lambda: has["now"])
    while not any(x["id"] == "bargain" for x in d.items()):
        d.swap()
    has["now"] = frozenset({"com.tencent.mm"})
    one = next(x for x in d.items() if x["id"] == "bargain")
    assert one["hint"] == "先在手机上装闲鱼" and one["missing"] == ["闲鱼"]
