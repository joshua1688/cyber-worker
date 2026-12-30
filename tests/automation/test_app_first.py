"""先用 App 或小程序：没装、没接手机的先问用户，问过、选过网站的不再拦；网站拦着时提醒改用 App。"""
import pytest

from cyber_worker.automation.agent.tools.web import APP_HINT
from cyber_worker.automation.live import LiveRunner
from cyber_worker.engine import choice
from cyber_worker.engine.planner import app_first, check
from cyber_worker.engine.planner.prompt import PROMPT, device_lines
from cyber_worker.engine.planner.situation import Rejected, Situation


def hint(why, apps):
    rt = LiveRunner.__new__(LiveRunner)
    rt.device_apps = apps
    return rt._app_hint(why)


def test_only_a_blocked_page_with_a_device_mentions_the_app():
    phone = lambda: ("手机（Pixel 6）：微信",)  # noqa: E731
    for why in ("这个网页不让程序看（403），可能要登录", "这个网站要先过人机验证，读不了，换一个来源"):
        assert hint(why, phone) == APP_HINT
        assert hint(why, lambda: ()) == hint(why, None) == ""
    assert hint("这个网页不存在（404）", phone) == ""


def test_the_device_list_points_at_the_rule_by_its_name():
    head = device_lines(Situation(task="", devices=("手机（Pixel 6）：微信",)))[0]
    name = head.split("见「")[1].split("」")[0]
    assert f"**{name}" in PROMPT.read_text("utf-8")


class Store(dict):
    def load(self, key=""):
        return list(self.get(key, []))

    def save(self, items, key=""):
        self[key] = list(items)


TASK = "去淘宝看看得宝纸巾 18 包多少钱"
PAGE = {"target": "https://s.taobao.com/search?q=纸巾"}
PHONE = ("手机（Pixel 6）：微信、QQ",)


def told(tool="open", args=PAGE, **s):
    try:
        app_first.check(tool, args, Situation(**{"task": TASK, "devices": PHONE, **s}))
    except Rejected as e:
        return str(e)
    return ""


def test_a_missing_app_is_asked_about_before_the_website():
    got = told()
    assert "没装淘宝" in got and "「在手机上装」「用小程序」「直接去网站查」" in got
    assert "用小程序" not in told(devices=("手机（Pixel 6）：QQ",))
    assert "没装" in told("web_search", {"query": "得宝纸巾 18 包 淘宝价格"})


def test_without_a_device_it_offers_to_connect_one():
    assert "接上手机，一步步教我" in told(devices=())


def test_an_installed_app_is_used():
    phone = ("手机（Pixel 6）：微信、淘宝",)
    assert "用 App 看" in told(devices=phone)
    asked = ("问了用户「手机上没装淘宝，App 能看到更全的，怎么查？」，用户回答：在手机上装", "打开「淘宝」")
    for tool, args in (("open", PAGE), ("device", {"action": "open_app", "app": "Chrome"})):
        assert "问登录" in told(tool, args, devices=phone, done=asked)
        assert told(tool, args, devices=phone, done=(*asked, "问了用户「淘宝要登录，怎么登？」，用户回答：不用了")) == ""
        assert told(tool, args, devices=phone, done=asked, steers=("直接去网站查",)) == ""
    assert told("device", {"action": "open_app", "app": "Chrome"}, devices=phone) == ""
    # 因为截不了屏问登录、选了「改用网页版」：不再拦
    assert told("open", PAGE, devices=phone, done=asked, steers=("改用网页版",)) == ""


@pytest.mark.parametrize("s", [
    {"done": ("问了用户「要装吗」，用户回答：直接去网站查",)}, {"history": (("直接去网站查", "好"),)}, {"unattended": True},
    {"task": "用网页版看看淘宝上纸巾多少钱"}, {"task": "看看 https://s.taobao.com/search?q=纸巾 多少钱"}])
def test_asked_or_chosen_already_goes_on(s):
    assert told(**s) == ""


def test_other_pages_and_plain_reading_are_left_alone():
    assert told("web_fetch", {"url": "https://www.taobao.com/a"}) == ""
    assert told(args={"target": "https://www.gov.cn"}) == told(args={"target": "计算器"}) == ""
    assert told("web_search", {"query": "京东 2026 年财报"}) == ""


def test_three_website_picks_on_any_platform_become_a_habit():
    habits, memory = choice.Habits(Store()), []
    for title in ("直接去网站查", "用网页版查", "去网站"):
        assert told(memory=tuple(memory)) != ""
        options, about = app_first.same_question([{"title": "在手机上装"}, {"title": title}])
        if habits.vote(about, options[1]["title"]):
            memory.append(choice.habit_line(about, options[1]["title"]))
    assert options[-1]["title"] == app_first.WEB
    assert len(memory) == 1 and told(memory=tuple(memory)) == ""
    assert told(memory=("用户平时用网页版看新闻",)) != ""  # 说的是别的事


def test_other_questions_keep_their_own_name():
    for titles in (("登录网页版", "在手机上看"), ("打开网页看看", "只下载")):
        options = [{"title": t} for t in titles]
        assert app_first.same_question(options) == (options, "")


def test_an_installed_app_is_not_asked_about():
    args = {"question": "用哪种方式？", "options": [{"title": "用手机上的淘宝 App"}, {"title": "直接去网站查"}]}
    phone = ("手机（Pixel 6）：微信、淘宝",)
    with pytest.raises(Rejected, match="装着淘宝"):
        check({"tool": "ask_user", "args": args}, Situation(task=TASK, devices=phone))
    for s in (Situation(task=TASK, devices=PHONE), Situation(task=TASK, devices=phone, done=("打开「淘宝」",)),
              Situation(task="比比淘宝和京东的纸巾", devices=phone)):
        assert check({"tool": "ask_user", "args": args}, s).tool == "ask_user"


@pytest.mark.parametrize("target", ["手机", "手机（Pixel 6）", "Pixel 6"])
def test_there_is_always_a_way_forward_with_an_installed_app(target):
    """网站、多问一句都不让走，借设备这条就必须走得通：几条规矩不能把路全堵死。"""
    s = Situation(task=TASK, building="淘宝搜商品", devices=("手机（Pixel 6）：微信、淘宝",), programs=("Safari",))
    assert check({"tool": "open", "args": {"target": target, "borrow": True}}, s).tool == "open"
    with pytest.raises(Rejected):  # 没点名手机上的应用：照旧要问
        check({"tool": "open", "args": {"target": target, "borrow": True}},
              Situation(task="算一下 1+1", building="算", devices=s.devices))


def test_a_login_box_is_answered_by_asking_not_by_walking_around():
    form = (("e1", "密码登录"), ("e2", "扫码登录更安全"), ("e3", "登录"))
    opened = "打开 https://s.taobao.com/search?q=纸巾"
    s = {"screen": form, "steers": ("用电脑浏览器查",), "done": (opened, "按 Escape（画面没有变化）")}
    for tool in ("wait", "scroll", "web_search", "finish"):
        assert "qr: true" in told(tool, {"query": "纸巾"}, **s)
    assert told("click", {"target": "e2"}, **s) == ""  # 点开扫码要放行
    assert told("wait", {}, **{**s, "done": (opened,)}) == ""  # 刚打开：让它先试着关一次
    assert "qr: true" in told("web_search", {"query": "纸巾"}, **{**s, "done": (opened,)})  # 换地方搜：马上拦
    assert told("wait", {}, **{**s, "done": (*s["done"], "问了用户「怎么登？」，用户回答：不登了")}) == ""
    article = tuple((f"p{i}", f"第 {i} 段正文，讲了很多和登录没有关系的内容") for i in range(12))
    assert told("wait", {}, **{**s, "screen": (*form, *article), "done": ("打开 https://example.com/a", "按 Escape")}) == ""
