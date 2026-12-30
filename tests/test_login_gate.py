"""要登录才拿得到的先问用户：不管哪个网站、哪个 App。"""
import pytest

from cyber_worker.engine.planner import check, login_gate
from cyber_worker.engine.planner.situation import Rejected, Situation

FORM = (("e1", "密码登录"), ("e30", "后退"), ("e7", "关闭"), ("e2", "扫码登录"), ("e3", "忘记密码"))
ARTICLE = tuple((f"p{i}", f"第 {i} 段正文，讲了很多和登录没有关系的内容") for i in range(12))
DONE = ("打开 https://data.example.com", "按 Enter（整个画面换了）")


def told(tool, args=None, **s):
    s = {"task": "查一下这家公司的年报", "building": "查年报", "screen": FORM, "done": DONE, "programs": ("Safari",), **s}
    try:
        check({"tool": tool, "args": args or {}}, Situation(**s))
    except Rejected as e:
        return str(e)
    return ""


@pytest.mark.parametrize("opened", ["打开 https://www.jd.com", "打开 https://data.example.com", "打开「某个 App」"])
def test_a_login_page_anywhere_is_asked_about(opened):
    s = {"done": (opened, DONE[1])}
    assert "qr: true" in told("go_back", **s)
    assert "qr: true" in told("click", {"target": "e30"}, **s)
    assert "qr: true" in told("close_tab", **s)
    assert "qr: true" in told("web_search", {"query": "年报"}, **s)
    assert "qr: true" not in told("click", {"target": "e2"}, **s)  # 点开扫码要放行


def test_typing_another_address_is_walking_around_too():
    bar = (*FORM, ("e80", "输入框（地址和搜索）"), ("e4", "输入框（手机号）"))
    hop = [{"tool": "click", "args": {"target": "e80"}}, {"tool": "type", "args": {"text": "https://s.taobao.com/search?q=纸巾"}}]
    assert "qr: true" in told("steps", {"list": hop}, screen=bar)
    assert "qr: true" in told("type", {"text": "https://s.taobao.com/search?q=纸巾"}, screen=bar)
    assert "qr: true" not in told("click", {"target": "e4"}, screen=bar)
    typed = ("打开 https://www.jd.com", "输入 https://s.taobao.com/search?q=纸巾", "按 Enter")  # 这样去的也认得出是大平台
    assert "qr: true" in told("web_search", {"query": "纸巾"}, screen=(*FORM, *ARTICLE), done=typed)


def test_a_box_may_be_closed_once():
    assert "qr: true" not in told("click", {"target": "e7"})
    assert "qr: true" in told("click", {"target": "e7"}, done=(*DONE, "点击 e7（关闭）（一闪就没了）"))


def test_it_stops_after_the_user_was_asked_or_nobody_is_there():
    assert "qr: true" not in told("go_back", done=(*DONE, "问了用户「怎么登？」，用户回答：扫码登录好了"))
    gone = (*DONE, "问了用户「怎么登？」，用户回答：不登了，换个办法查", "打开 https://other.example.com", "按 Enter")
    assert "qr: true" not in told("go_back", done=gone)
    assert "qr: true" not in told("go_back", unattended=True)


def test_a_page_with_content_is_not_a_login_page():
    """文章里提到登录、页面角上有登录按钮、小网站盖着的登录框：都不拦。"""
    assert "qr: true" not in told("go_back", screen=(("e1", "登录"), *ARTICLE))
    assert "qr: true" not in told("go_back", screen=(*FORM, *ARTICLE))
    assert "qr: true" in told("go_back", screen=(*FORM, *ARTICLE), done=("打开 https://www.jd.com", DONE[1]))  # 大平台关了还会弹


def test_a_login_page_read_in_the_background_is_said_and_asked():
    assert login_gate.page_note("https://passport.jd.com/new/login.aspx", "京东", "") and \
        login_gate.page_note("https://a.com/x", "用户登录 - 某某", "请输入账号")
    assert not login_gate.page_note("https://a.com/x", "怎么找回登录密码", "正文" * 900)
    assert login_gate.refused("这个网页不让程序看（401），可能要登录")
    assert not login_gate.refused("这个网页不让程序看（403），可能要登录")
    done = ["看了网页 https://a.com" + login_gate.PAGE_NOTE]
    assert login_gate.gave_up("猫砂没查到价格", done) and not login_gate.gave_up("猫砂 39 元", done)
    assert not login_gate.gave_up("猫砂没查到价格", [*done, "问了用户「怎么登录京东？」，用户回答：不登了"])


def test_a_failed_open_in_the_history_does_not_break_the_check():
    failed = ("打开 https://www.bilibili.com 失败：网页还没出来（白屏）", "按 Escape")
    assert "qr: true" not in told("go_back", screen=ARTICLE, done=failed)
    assert "qr: true" in told("go_back", screen=(*FORM, *ARTICLE), done=("打开 https://www.jd.com 失败：没加载完", "按 Escape"))


def test_a_login_page_left_by_an_earlier_task_is_ignored():
    assert "qr: true" not in told("finish", {"result": "好了"}, done=("已在后台开始：抓列表", "看网页 https://a.com：正文"))
