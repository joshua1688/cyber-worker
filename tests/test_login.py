"""网站要登录：认登录二维码、扫码时盯着登录页、聊天软件里的登录办法、手机上输密码的局域网小网页。"""
import threading
import time
import urllib.parse
import urllib.request

import cv2
import numpy as np
import pytest

from cyber_worker.automation.agent.tools import qr_login
from cyber_worker.automation.vision import qr
from cyber_worker.engine import notify_login
from cyber_worker.engine.notify import Bot, Notifier, asked
from cyber_worker.engine.ports.notify import Inbound
from cyber_worker.studio import lan_login


def _code(text="https://example.com/login?k=1", side=240):
    img = cv2.QRCodeEncoder.create().encode(text)
    img = cv2.resize(img, (side, side), interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def _page(code=None, at=(300, 120)):
    page = np.full((600, 900, 3), 245, np.uint8)
    if code is not None:
        y, x = at
        page[y:y + code.shape[0], x:x + code.shape[1]] = code
    return page


def test_finds_the_login_code_with_its_white_margin():
    box = qr.find(_page(_code()))
    assert box is not None
    x0, y0, x1, y1 = box
    assert abs((x0 + x1) / 2 - 240) < 10 and abs((y0 + y1) / 2 - 420) < 10  # 码在 (120, 300) 起的 240 见方里
    assert x0 >= 116 and x1 <= 364 and x1 - x0 > 150  # 带白边，不出白底卡片（差一两个像素不算）
    assert qr.find(_page()) is None


def test_same_code_vs_new_code():
    a, b = _code("one"), _code("two")
    assert qr.same(a, a.copy()) and not qr.same(a, b)


class _Driver:
    def __init__(self, frames, texts):
        self.frames, self.texts, self.clicks = frames, texts, []

    def capture(self):
        return self.frames[0] if len(self.frames) == 1 else self.frames.pop(0)

    def elements(self):
        return [("e1", t) for t in (self.texts[0] if len(self.texts) == 1 else self.texts.pop(0))]

    def geometry(self):
        from types import SimpleNamespace
        return SimpleNamespace(x=0, y=0, width=900, height=600, scale=1.0)

    def click_at(self, x, y):
        self.clicks.append((x, y))

    def click(self, ref):
        self.clicks.append(ref)


class _Ocr:
    def __init__(self):
        self.said = ""

    def read(self, img):
        from types import SimpleNamespace
        return [SimpleNamespace(text=self.said)] if self.said else []


class _Rt:
    def __init__(self, tmp):
        self.capture_dir, self._lock, self.version, self.events = tmp, threading.Lock(), 0, []
        self.ocr_engine = _Ocr()

    def _emit(self, kind, **payload):
        self.events.append((kind, payload))

    def _op(self, run, kind, info, at=None):
        self.events.append(("op", {"kind": kind, **info}))


class _Run:
    id, qr, screen = "r1", None, None


def _watch(tmp_path, frames, texts):
    login = qr_login.QrLogin(_Rt(tmp_path), _Run(), _Driver(frames, texts))
    login.next = 0
    return login


def _tick(login):
    login.next = 0
    return login.tick()


def test_watching_the_login_page(tmp_path):
    code, new = _page(_code("one")), _page(_code("two"))
    login = _watch(tmp_path, [code], [["扫码登录"]])
    assert login.start() and login.run.qr["state"] == "show" and login.run.qr["n"] == 1
    login.driver.frames = [new]  # 网站换了一张码：截新的，告诉聊天软件
    assert _tick(login) is None and login.run.qr["n"] == 2
    assert login.rt.events[-1][0] == "qr" and login.rt.events[-1][1]["state"] == "new"
    login.driver.frames, login.driver.texts = [_page()], [["扫描成功，请在手机上确认"]]
    assert _tick(login) is None and login.run.qr["state"] == "scanned"
    login.driver.texts = [["我的收藏夹"]]  # 看到过「扫描成功」，那页字没了、码也没了：就是登录进去了
    assert _tick(login) == qr_login.DONE_REPLY


def test_a_code_gone_without_a_word_needs_a_few_looks(tmp_path):
    login = _watch(tmp_path, [_page(_code("one"))], [["扫码登录"]])
    assert login.start()
    login.rt.locate = lambda png, ask: pytest.fail("码不见了还去问模型码在哪：一问几十秒，登录好了也看不到")
    login.driver.frames = [_page()]
    got = [_tick(login) for _ in range(qr_login.GONE_TICKS)]
    assert got == [None] * (qr_login.GONE_TICKS - 1) + [qr_login.DONE_REPLY]


def test_expired_code_is_clicked_to_refresh(tmp_path):
    login = _watch(tmp_path, [_page(_code())], [["扫码登录"]])
    assert login.start()
    login.driver.texts = [["二维码已过期，点击刷新"]]
    for _ in range(qr_login.REFRESH_MAX + 2):
        assert _tick(login) is None
    assert len(login.driver.clicks) == qr_login.REFRESH_MAX
    assert login.driver.clicks[0] == "e1"  # 先点写着「点击刷新」的那个控件
    x, y = login.driver.clicks[1]
    assert abs(x - 240) < 10 and abs(y - 420) < 10  # 点在码的正中间


def _covered(code):  # 过期的码：中间盖一块写着「已过期」的牌子，码读不出了
    faded = (code.astype(np.int32) * 0.15 + 255 * 0.85).astype(np.uint8)  # 整张变淡
    page = _page(faded)
    page[360:480, 300:540] = 255
    return page


def test_code_covered_by_expired_note_is_refreshed_not_shown(tmp_path):
    login = _watch(tmp_path, [_page(_code("one"))], [["扫码登录"]])  # 控件里读不到「过期」
    assert login.start()
    login.rt.ocr_engine.said = "二维码已过期 请点击刷新"
    login.driver.frames = [_covered(_code("one"))]
    assert _tick(login) is None
    assert login.run.qr["n"] == 1 and len(login.driver.clicks) == 1  # 点了刷新，没把过期的码换上去
    login.rt.ocr_engine.said = ""
    login.driver.frames = [_page(_code("two"))]
    assert _tick(login) is None and login.run.qr["n"] == 2


def test_code_covered_by_scanned_note_is_not_a_new_code(tmp_path):
    login = _watch(tmp_path, [_page(_code("one"))], [["扫码登录"]])
    assert login.start()
    login.rt.ocr_engine.said = "扫码成功 请在手机上确认"
    login.driver.frames = [_covered(_code("one"))]
    assert _tick(login) is None
    assert login.run.qr["n"] == 1 and login.run.qr["state"] == "scanned" and not login.driver.clicks


def test_refresh_button_first_then_the_code(tmp_path):
    login = _watch(tmp_path, [_page(_code())], [["扫码登录"]])
    assert login.start()
    login.driver.texts = [["二维码已失效", "刷新二维码"]]
    _tick(login)
    _tick(login)  # 点了按钮还是过期：下一回点码本身
    assert login.driver.clicks[0] == "e1" and isinstance(login.driver.clicks[1], tuple)


def test_no_code_on_screen_means_no_scan_question(tmp_path):
    assert not _watch(tmp_path, [_page()], [[""]]).start()


LOGIN_OPTS = [{"title": "告诉你账号、密码，你来填", "secrets": ["账号", "密码"]},
              {"title": "我来操作", "takeover": True}, {"title": "不用了"}]


def test_chat_options_replace_window_only_ways():
    got = notify_login.for_chat(LOGIN_OPTS, "http://192.168.1.5:9977/l/x", False)
    assert [o["title"] for o in got] == [notify_login.PHONE_TITLE, notify_login.HOLD_TITLE, "不用了"]
    both = notify_login.for_chat(LOGIN_OPTS, "http://x", True)
    assert notify_login.CHAT_TITLE in [o["title"] for o in both]
    none = notify_login.for_chat(LOGIN_OPTS, None, False)
    assert [o["title"] for o in none] == [notify_login.HOLD_TITLE, "不用了"]  # 两个「回电脑前再弄」只留一个
    n = asked("要登录", got)
    assert n.buttons[0].url == "http://192.168.1.5:9977/l/x" and not n.buttons[1].url


class _Chan:
    two_way = True
    state = ("connected", "")

    def __init__(self):
        self.replies, self.deleted, self.sent = [], [], []

    def send(self, notice):
        self.sent.append(notice)

    def reply(self, target, notice):
        self.replies.append(notice.text)

    def delete(self, target, msg_id):
        self.deleted.append(msg_id)

    def start(self, on_message):
        pass

    def stop(self):
        pass


def _wait(cond):
    for _ in range(100):
        if cond():
            return True
        time.sleep(0.02)
    return False


def _notifier(chan, **kw):
    said, given, held = [], [], []
    n = Notifier(say=lambda t: (said.append(t) or "r1", True), give_secrets=lambda w, v: given.append((w, v)),
                 hold=held.append, login_link=lambda w, r, k, s: "http://192.168.1.5:9977/l/tok", **kw)
    n.put(Bot("b", "Telegram", chan, {"ask"}))
    n.event("ask", {"run_id": "r1", "worker": "w1", "site": "example.com", "text": "要登录", "options": LOGIN_OPTS})
    return n, said, given, held


def test_hold_keeps_the_question_waiting_and_nothing_reaches_the_model():
    chan = _Chan()
    n, said, _, held = _notifier(chan)
    n.heard("b", Inbound("2", "c"))
    assert held == ["w1"] and not said
    assert _wait(lambda: notify_login.HOLD_REPLY in chan.replies)


def test_password_in_chat_is_deleted_and_never_reaches_the_model():
    chan = _Chan()
    n, said, given, _ = _notifier(chan, secrets_in_chat=lambda: True)
    n.heard("b", Inbound("2", "c"))  # 第 2 项：在这里回账号密码
    n.heard("b", Inbound("zhangsan", "c", msg_id="11"))
    n.heard("b", Inbound("hunter2", "c", msg_id="12"))
    assert chan.deleted == ["11", "12"] and not said
    assert given == [("w1", {"账号": "zhangsan", "密码": "hunter2"})]
    assert _wait(lambda: notify_login.GOT_ALL in chan.replies)


def test_status_clears_the_login_question():
    n, said, _, held = _notifier(_Chan())
    n.event("status", {"run_id": "r1", "phase": "think"})
    n.heard("b", Inbound("2", "c"))
    assert not said and not held  # 那一问过去了：说一声，不当成新的一句话


def test_phone_page_takes_the_password_once(monkeypatch, tmp_path):
    monkeypatch.setattr(lan_login, "lan_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(lan_login, "PORTS", {"http": 0, "https": 0})
    monkeypatch.setattr(lan_login, "FALLBACK", 0)
    given = []
    lan = lan_login.LanLogin(give=lambda w, v: given.append((w, v)), https=lambda: False, cert_dir=tmp_path)
    try:
        url = lan.link("w1", "r1", ["账号", "密码"], "example.com")
        assert url and url.startswith("http://127.0.0.1:")
        page = urllib.request.urlopen(url, timeout=5).read().decode()
        assert "example.com 要登录" in page and 'type="password"' in page
        form = urllib.parse.urlencode({"账号": "zhangsan", "密码": "hunter2"}).encode()
        done = urllib.request.urlopen(url, data=form, timeout=5).read().decode()
        assert "交给助手了" in done and given == [("w1", {"账号": "zhangsan", "密码": "hunter2"})]
        again = urllib.request.urlopen(url, data=form, timeout=5).read().decode()
        assert "过期" in again and len(given) == 1  # 用过一次就作废
        assert urllib.request.urlopen(url.replace("/l/", "/l/x"), timeout=5).read().decode().count("过期")
    finally:
        lan.stop()


def test_default_port_leaves_the_number_out(monkeypatch, tmp_path):
    monkeypatch.setattr(lan_login, "lan_ip", lambda: "192.168.1.5")
    lan = lan_login.LanLogin(give=lambda w, v: None, https=lambda: False, cert_dir=tmp_path)
    from types import SimpleNamespace
    lan._ensure = lambda: True
    lan._scheme = "http"
    lan._server = SimpleNamespace(server_address=("0.0.0.0", 80))
    assert lan.link("w1", "r1", ["密码"], "example.com").startswith("http://192.168.1.5/l/")
    lan._server = SimpleNamespace(server_address=("0.0.0.0", 8443))
    assert lan.link("w1", "r1", ["密码"], "example.com").startswith("http://192.168.1.5:8443/l/")


def test_lan_only():
    assert lan_login.from_lan("192.168.1.9") and lan_login.from_lan("10.0.0.2")
    assert not lan_login.from_lan("8.8.8.8")


def _judged(tmp_path, frames, texts, verdict):
    from cyber_worker.engine.qr_judge import Verdict
    login = _watch(tmp_path, frames, texts)
    login.rt.qr_judge = lambda png, n: Verdict(*verdict) if verdict else None
    login.judge = login.rt.qr_judge
    return login


def test_two_codes_the_model_picks_the_login_one(tmp_path):
    page = _page(_code("login", 200), at=(40, 40))
    page[340:580, 600:840] = _code("download")  # 「下载 App」的码更大
    login = _judged(tmp_path, [page], [["扫码登录"]], (2, "正常", None))
    assert login.start()
    assert login.box[0] < 100  # 挑了模型说的第 2 个，不是最大的那个


def test_unknown_words_on_an_unreadable_code_ask_the_model(tmp_path):
    login = _judged(tmp_path, [_page(_code("one"))], [["扫码登录"]], (1, "过期", (0.1, 0.1, 0.2, 0.2)))
    assert login.start()
    login.rt.ocr_engine.said = "这张码不能用了"  # 词表里没有的说法
    login.driver.frames = [_covered(_code("one"))]
    assert _tick(login) is None
    (x, y), = login.driver.clicks
    assert (round(x), round(y)) == (135, 90) and login.run.qr["n"] == 1  # 点模型指的地方，过期图不挂上去


def test_model_says_scanned(tmp_path):
    login = _judged(tmp_path, [_page(_code("one"))], [["扫码登录"]], (1, "已扫", None))
    assert login.start()
    login.rt.ocr_engine.said = "✓"
    login.driver.frames = [_covered(_code("one"))]
    _tick(login)
    assert login.run.qr["state"] == "scanned" and login.run.qr["n"] == 1


def test_judge_reads_the_model_answer():
    from cyber_worker.engine import qr_judge

    class _Llm:
        def chat(self, messages, **kw):
            return '{"login": 2, "state": "过期", "refresh": [100, 200, 300, 400]}'

    v = qr_judge.judge(_Llm(), b"png", 2)
    assert v.login == 2 and v.state == "过期" and v.refresh == (0.1, 0.2, 0.3, 0.4)


def test_a_login_code_the_multi_detector_misses_is_still_found():
    """暗色登录框里的码：一次找多个的认不出，换大小单个找认得出。"""
    from pathlib import Path

    import cv2

    from cyber_worker.automation.vision import qr
    img = cv2.imread(str(Path(__file__).parent / "fixtures" / "qr" / "login_card_dark.png"))
    x0, y0, x1, _y1 = qr.find(img)
    assert 100 < x0 < 130 and 140 < y0 < 170 and 140 < x1 - x0 < 170


def test_asks_the_model_where_the_code_is_only_when_the_page_says_scan():
    """程序一个码都没认出、画面上又写着「扫码」：问模型码在哪，框回来的地方像码才用。"""
    import numpy as np

    from cyber_worker.automation.agent.tools import qr_login
    page = _page(_code())
    asked = []

    class Rt:
        capture_dir = ""
        qr_judge = None
        _op = None

        def locate(self, png, ask):
            asked.append(ask)
            return (120 / page.shape[1], 300 / page.shape[0], 360 / page.shape[1], 540 / page.shape[0])

    scan = qr_login.QrLogin(Rt(), None, None)
    scan._texts = lambda: "打开 App 扫码登录"
    blank = np.full_like(page, 255)
    assert scan._ask_where(blank) == []  # 指的地方一片白：不像码，不用
    assert scan._ask_where(page)  # 指的地方是码
    scan._texts = lambda: "账号 密码 登录"
    assert scan._ask_where(page) == [] and len(asked) == 2  # 没说要扫码：不问


def test_waiting_for_the_phone_is_not_taken_for_logged_in(tmp_path):
    """微信扫完以后码收走了，写着「需在手机上完成登录」：还在等，不能当成登录好了把二维码收掉。"""
    login = _watch(tmp_path, [_page(_code("one"))], [["在手机上打开微信扫码登录"]])
    assert login.start() and _tick(login) is None and login.run.qr["state"] == "show"
    login.driver.frames, login.driver.texts = [_page()], [["需在手机上完成登录", "取消"]]
    assert [_tick(login) for _ in range(qr_login.GONE_TICKS + 3)] == [None] * (qr_login.GONE_TICKS + 3)
    assert login.run.qr["state"] == "scanned"
    login.driver.texts = [["搜索"]]
    assert [_tick(login) for _ in range(qr_login.GONE_TICKS)][-1] == qr_login.DONE_REPLY


@pytest.mark.parametrize("works", ["text", "icon", "none"])
def test_the_code_behind_the_login_form_is_opened_first(tmp_path, monkeypatch, works):
    """先给的是账号密码：点「扫码登录」那行字，没反应再点模型指的小图标；都不行就不带码。"""
    monkeypatch.setattr(qr_login, "OPEN_WAIT", 0)
    login = _watch(tmp_path, [_page()], [["扫码登录更安全", "输入框：请输入登录密码"]])
    login.rt.locate = lambda png, what: (0.6, 0.1, 0.64, 0.16) if what == qr_login.ASK_ENTRY else None
    driver, shown = login.driver, _page(_code())
    driver.capture = lambda: shown if ((driver.clicks == ["e1"] and works == "text")
                                       or (len(driver.clicks) == 2 and works == "icon")) else _page()
    assert login.start() is (works != "none")
    assert driver.clicks[0] == "e1" and len(driver.clicks) == (1 if works == "text" else 2)


def test_the_login_code_is_taken_like_any_other_screenshot(tmp_path, monkeypatch):
    """框住、快门响过，码才放到问题下面；网站换了新码再截一次，再响一次。"""
    waits = []
    monkeypatch.setattr(qr_login.time, "sleep", waits.append)
    login = _watch(tmp_path, [_page(_code("one"))], [["扫码登录"]])
    login.run.screen = (0, 0, 900, 600)
    assert login.start() and max(waits) > 1
    ops = [p["kind"] for k, p in login.rt.events if k == "op"]
    assert ops == ["frame", "shutter"]
    login.driver.frames = [_page(_code("two"))]
    _tick(login)
    assert [p["kind"] for k, p in login.rt.events if k == "op"] == ops * 2


def test_a_closed_login_window_does_not_break_the_task(tmp_path):
    from cyber_worker.automation.live import LiveError
    login = _watch(tmp_path, [_page()], [[]])
    login.driver.capture = lambda: (_ for _ in ()).throw(LiveError("找不到这个程序的窗口"))
    assert not login.start() and login.gone
