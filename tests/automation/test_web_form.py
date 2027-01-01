"""填好的网页表单：点了头才交，只按一次；没登录、没附上图、看不到结果都照实说。"""
from types import SimpleNamespace

import pytest
from live_fakes import D, FakeDriver, agent_runner, wait_end

from cyber_worker.automation.agent.offer import Offer, WebForm
from cyber_worker.automation.agent.tools import web_form

URL, NEW = "https://github.com/a/b/issues/new?title=t", "https://github.com/a/b/issues/7"


class Form(FakeDriver):
    """一个填好的网页：按「Create」以后网址换成新建好的那条。"""
    def __init__(self, url=URL, works=True, uploads=True):
        super().__init__([("e1", "输入框：内容"), ("e2", "Create more"), ("e3", "Create ( command enter )"), ("e4", "Add files")])
        self.url, self.works, self.uploads, self.files = url, works, uploads, []

    def find(self, text="", pattern="", role=""):
        return 1

    def page_url(self):
        return self.url

    def panel_open(self):
        return True

    def choose_file(self, path):
        self.files.append(path)
        if self.uploads:
            self.page[0] = ("e1", "输入框：内容 user-attachments/1")
        return "好"

    def click(self, ref):
        super().click(ref)
        if ref == "e3" and self.works:
            self.url = NEW


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    for name in ("LOAD_WAIT", "UPLOAD_WAIT", "DONE_WAIT", "PANEL_WAIT"):
        monkeypatch.setattr(web_form, name, 0.05)


def go(driver, replies, plan=()):
    def build(values):
        return WebForm(URL, ("Create",), r"/issues/\d+", "GitHub", "/tmp/a.png" if values["带上截图"] else "", ("Add files",),
                       "user-attachments", "Uploading")
    offer = Offer("issue:1", "提交吗？", "提交", "先不提交", build, ({"type": "toggle", "label": "带上截图", "value": True},))
    card = {"kind": "show", "view": "blocks", "blocks": [], "pics": []}
    say = {"say": "报告放进聊天了", "card": card, "data": {}, "offer": offer}
    r, *_ = agent_runner([D("app_do", action="task.report", args={}), *plan], driver)
    r.actions = SimpleNamespace(run=lambda *a, **k: say, query=lambda *a: "")
    asked, left = [], list(replies)
    r._wait_answer = lambda run, q, options=None, **k: (asked.append((q, k["fields"])), left.pop(0))[1]
    r.start("把刚才失败的那件反馈给开发者")
    return wait_end(r), asked


def clicks(driver):
    return [c[1] for c in driver.calls if c[0] == "click"]


def test_it_is_submitted_once_after_the_yes_and_the_link_comes_back():
    d = Form()
    st, asked = go(d, ["提交"])
    assert st["status"] == "done" and NEW in (st["note"] or st["result"])
    assert clicks(d) == ["e4", "e3"] and d.files == ["/tmp/a.png"] and len(asked) == 1


@pytest.mark.parametrize("reply", ["先不提交", "不要提交", None])
def test_no_or_silence_never_opens_the_page(reply):
    d = Form()
    st, _ = go(d, [reply])
    assert st["status"] == "done" and not [c for c in d.calls if c[0] in ("open", "click")]


def test_something_else_goes_back_to_the_model():
    d = Form()
    st, _ = go(d, ["标题不对，改一下"], [D("finish", result="好，我改")])
    assert not clicks(d) and "改" in st["result"]


def test_changing_a_field_first_asks_again_and_sticks():
    d = Form()
    _, asked = go(d, ["带上截图：不要", "提交"])
    assert asked[1][1][0]["value"] is False and clicks(d) == ["e3"] and not d.files


def test_a_picture_that_did_not_upload_is_asked_about_not_dropped():
    d = Form(uploads=False)
    _, asked = go(d, ["提交", "先不提交"])
    assert "不带截图" in asked[1][0] and clicks(d) == ["e4"]


def test_no_result_page_is_said_plainly_and_not_pressed_again():
    d = Form(works=False)
    st, _ = go(d, ["提交\n带上截图：不要"])
    assert st["status"] == "failed" and clicks(d) == ["e3"] and "别急着" in st["error"]


def test_signed_out_keeps_the_yes_for_after_the_login():
    d = Form(url="https://github.com/login?return_to=x")
    again = D("app_do", action="task.report", args={})
    real = d.open

    def open_(target):  # 第二次打开时已经登好了
        d.url = URL if ("open", URL) in d.calls else d.url
        real(target)
    d.open = open_
    st, asked = go(d, ["提交\n带上截图：不要"], [again])
    assert len(asked) == 1 and clicks(d) == ["e3"] and NEW in (st["note"] or st["result"])


def test_the_picture_goes_to_the_end_and_is_seen_in_a_long_body():
    class Long(Form):
        """正文很长：给模型看的那份截断了，末尾的图只在全文里。"""
        def body_end(self):
            self.calls.append(("body_end",))

        def body_text(self):
            return "字" * 3000 + ("user-attachments/1" if self.files else "")

        def choose_file(self, path):
            self.files.append(path)
            return "好"
    d = Long()
    st, _ = go(d, ["提交"])
    assert st["status"] == "done" and clicks(d) == ["e4", "e3"]
    assert d.calls.index(("body_end",)) < next(i for i, c in enumerate(d.calls) if c[:2] == ("click", "e4"))
