"""把填好的网页表单交上去（form submission）：先问用户，点了头才在助手自己的浏览器里打开、附图、按提交。

都由程序做，不经过模型：按哪个按钮、按几次、交没交上，不靠它判断。提交只按一次；看不到结果就照实说，不再按第二次。
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.offer import Offer, WebForm
from cyber_worker.automation.agent.registry import Turn
from cyber_worker.engine import form

ASK_WAIT = 30 * 60  # 等用户点头最多多久（秒）
ROUNDS = 6  # 只改了几项、还没点按钮：照改好的再问，最多几次
LOAD_WAIT, UPLOAD_WAIT, DONE_WAIT, PANEL_WAIT = 25.0, 60.0, 25.0, 8.0
POLL = 0.5
_SIGN_IN = re.compile(r"/(?:login|signin|sign_in|session)\b", re.I)
GONE = "填好的页面没打开，还没有提交"


def _wait(rt: Any, seconds: float, look: Callable[[], Any]) -> Any:
    end = time.monotonic() + seconds
    while True:
        rt._check()
        if got := look():
            return got
        if time.monotonic() >= end:
            return None
        rt._sleep(POLL)


def _button(driver: Any, names: tuple[str, ...]) -> tuple[str, str] | None:
    """画面上叫这个名字的按钮：（编号, 字）。名字后面可以跟一个写在括号里的快捷键（读出来是「Create ( command enter )」）；
    灰着按不了的不算。"""
    for name in names:
        rule = re.compile(rf"{re.escape(name)}(?:\s*\([^()]*\))?")
        if not driver.find("", pattern=rf"^{rule.pattern}$", role="button"):
            continue
        for ref, text in driver.elements():
            if rule.fullmatch(text.strip()):
                return ref, name
    return None


def _press(rt: Any, run: Any, screen: Any, driver: Any, ref: str, label: str, think: str) -> None:
    step = rt._begin(run, label, think, "click")
    if (at := driver.rect(ref)) is not None and screen is not None:
        rt._sleep(rt._mark(step, screen, at))
    driver.click(ref)
    step.hit = True
    rt._touch()


def _attach(rt: Any, c: Turn, web: WebForm) -> bool:
    """附上图：点附文件的按钮，在选文件的窗口里选，等它传完。"""
    driver = c.driver
    found = _wait(rt, LOAD_WAIT, lambda: _button(driver, web.attach))
    if found is None or not hasattr(driver, "choose_file"):
        return False
    if hasattr(driver, "body_end"):
        driver.body_end()
    _press(rt, c.run, c.screen, driver, found[0], "附上截图", "把打好码的截图加进去")
    if not _wait(rt, PANEL_WAIT, getattr(driver, "panel_open", lambda: True)):
        return False
    driver.choose_file(web.file)

    def sent() -> bool:
        text = driver.body_text() if hasattr(driver, "body_text") else "\n".join(t for _, t in driver.elements())
        return web.attached in text and not (web.uploading and web.uploading in text)
    return bool(_wait(rt, UPLOAD_WAIT, sent))


def submit(rt: Any, c: Turn, web: WebForm) -> tuple[str, str]:
    """（结果, 说明）：done + 新页面的网址 / login / no_file / failed + 原因。"""
    st = c.task
    st.driver, st.screen, st.ready = rt._open_program(c.run, web.url, f"到{web.site}打开填好的页面", st.done, st.held, st.stop,
                                                      st.driver, st.screen, st.ready)
    driver = st.driver
    if driver is None or not st.ready or " 失败：" in st.done[-1]:
        return "failed", GONE

    def there() -> Any:
        return "login" if _SIGN_IN.search(_url(driver)) else _button(driver, web.submit)
    found = _wait(rt, LOAD_WAIT, there)
    if found == "login":
        return "login", ""
    if found is None:
        return "failed", GONE
    if web.file:
        try:
            ok = _attach(rt, c, web)
        except LiveError:
            ok = False
        if not ok:
            return "no_file", ""
        found = _wait(rt, LOAD_WAIT, lambda: _button(driver, web.submit))
        if found is None:
            return "failed", GONE
    _press(rt, c.run, c.screen, driver, found[0], f"提交到{web.site}", "你点了头，现在提交")
    st.acted = True
    at = _wait(rt, DONE_WAIT, lambda: _url(driver) if re.search(web.done, _url(driver)) else "")
    return ("done", at) if at else ("failed", f"按了提交，但没看到提交成功的页面。到{web.site}上看一眼有没有，别急着再交一次")


def _url(driver: Any) -> str:
    return str(getattr(driver, "page_url", lambda: "")() or "")


DECLINED = {"outcome": "declined"}  # 用户自己不交：不是没办成，审计页不算进失败里


def settle(rt: Any, c: Turn, offer: Offer) -> None:
    """问、读回答、交出去。用户说了别的（要改内容）就交还模型。"""
    run = c.run
    fields = form.clean_fields([dict(f) for f in offer.fields])
    agreed = run.agreed.pop(offer.key, None)  # 上次点过头、停在登录：不再问
    question = offer.question
    for _ in range(ROUNDS):
        if agreed is None:
            actions = [{"title": offer.yes}, {"title": offer.no}]
            reply = rt._wait_answer(run, question, actions, wait=ASK_WAIT, fields=fields)
            if reply is None:
                c.end({"note": "没等到你点，先没提交。想交的时候再说一声。", **DECLINED})
                return
            got = form.read(reply, actions, fields)
            fields = form.filled(fields, got.values)
            if got.action is None and got.values and not got.other:  # 只改了几项：照改好的再问
                continue
            with rt._lock:
                run.choices.append({"question": question, "options": actions, "picked": got.action})
                rt.version += 1
            if got.action == 0 and (short := form.missing(fields)):
                question = f"还差：{form.SEP.join(short)}。{offer.question}"
                continue
            if got.action == 1:
                c.end({"note": offer.declined, **DECLINED})
                return
            if got.action is None:
                c.task.steers.append(reply)
                c.done.append(f"还没提交。问用户「{question}」，用户说：{got.other}。"
                              "要补充、改内容，就带上他说的再做一次刚才那一步；不想交了就 finish")
                return
        values = agreed if agreed is not None else form.values_of(fields)
        agreed = None
        end, why = submit(rt, c, web := offer.build(values))
        if end == "done":
            c.end({"note": f"提交好了：{why}"})
            return
        if end == "login":
            run.agreed[offer.key] = values
            c.done.append(f"用户已经同意提交，但浏览器里{web.site}没登录，还没交上去。"
                          "现在 ask_user 问用户怎么登（带 qr: true、secrets、takeover: true）；登好了再做一次刚才那一步，"
                          "不会再问他。用户说不登就到这里，照实说还没提交")
            return
        if end == "failed":
            c.end({"status": "failed", "error": why, "hint": ""})
            return
        fields = [{**f, "value": False} if f["type"] == "toggle" and f["value"] else f for f in fields]
        question = "截图没附上，还没有提交。不带截图提交吗？"
    c.end({"note": "先没提交。想交的时候再说一声。", **DECLINED})
