"""工作流：复用、新建、保存、后台回放"""

from __future__ import annotations

import threading
import time
from decimal import Decimal, DivisionByZero, InvalidOperation

from cyber_worker.automation import control
from cyber_worker.automation.agent.background_io import (
    BackgroundIO,
    Gate,
)
from cyber_worker.automation.agent.base import (
    VARIABLE,
    Driver,
    LiveCancelled,
    LiveError,
    Recorded,
    Rect,
    Target,
)
from cyber_worker.automation.agent.common import (
    PRESS_GAP,
    SETTLE,
)
from cyber_worker.automation.agent.recording import (
    Recording,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Run,
    Step,
)
from cyber_worker.automation.agent.tools import api_list
from cyber_worker.automation.agent.tools.screen import (
    TYPE_GAP,
    place,
)
from cyber_worker.engine import planner

WORKFLOW_NAME = "计算器算术"


def login_note(name: str, why: str) -> str:
    """工作流停在没登录：怎么登交给平常的登录流程（扫码、填账号密码、我来操作），登好了再跑一遍工作流。"""
    return (f"工作流「{name}」停下了：{why}程序还开着。现在点画面上的登录进到登录页，再 ask_user 问用户怎么登"
            "（带 qr: true、secrets、takeover: true）；登好了用 reuse_workflow 再跑一次这个工作流，不要自己照着点；"
            "用户说不登就到这里，照实说还没做")


def result_note(name: str, held: str = "") -> str:
    """工作流的步骤走完了、自己没说结果：看一眼画面再交差，不能走完就算做成；没做成的换别的办法接着做。"""
    return (f"工作流「{name}」的步骤都走完了，程序还开着。{held}先对照用户要的看画面。做成了就把看到的结果告诉他"
            "（搜东西就说搜到了哪几条），发过、点过、提交过的不再做一遍。没做成"
            "（网页没打开、出错、要验证、没搜到）不要停在这：自己想别的办法把他要的弄到，换个写法、换个网站、上网查都行，不是从原来那个网站得来的，说清从哪来。"
            "非过那道验证不可的，用 ask_user 带 takeover: true 请他来弄，弄好了接着做。"
            "都试过还不行，才用 fail 照实说试了什么、卡在哪")


REPLAY_MARK = "⟲ "  # 照存好的工作流做的那一步：页面把它画成回放图标，后面是工作流名和进度（计算器算术 · 3/3）


OPS = {"+": "加", "-": "减", "*": "乘", "×": "乘", "x": "乘", "X": "乘", "/": "除", "÷": "除"}


def expected(a: str, op: str, b: str) -> Decimal | None:
    try:
        x, y = Decimal(a), Decimal(b)
        return {"加": x + y, "减": x - y, "乘": x * y, "除": x / y if y else None}[OPS[op]]
    except (InvalidOperation, DivisionByZero):
        return None


def same_number(shown: str, want: Decimal | None) -> bool:
    """计算器显示的位数有限：除不尽时只比到它显示的那一位。"""
    if want is None:
        return False
    try:
        got = Decimal(shown)
    except InvalidOperation:
        return False
    return got == want or abs(got - want) < Decimal(10) ** got.as_tuple().exponent  # 差不到显示的最后一位


class WorkflowTools:
    """LiveRunner 的一部分（mixin）：工作流：复用、新建、保存、后台回放"""

    def _named(self, run: Run, held: dict, stop: threading.Event) -> dict:
        """点名要跑的工作流：在虚拟屏里照存好的步骤回放（判断、结束照流程走），每一步照常上思考链。"""
        with self._lock:
            run.task = True
            self.version += 1
        self._working(run)
        name = run.workflow
        found = self._library.backstage(name)
        if found is None:
            raise LiveError(f"没有叫「{name}」的工作流", "到应用页看看它还在不在。")
        workflow_id, start = found
        start = self._fill(start, run.inputs)
        self._begin(run, f"用现有工作流「{name}」", "照存好的步骤做").hit = True
        display, driver = self._tools(held)
        self._wire(run, driver)
        screen = self._show(run, held, stop, display, driver)
        self._claim(start, driver)
        driver.open(start)
        place(driver, screen)
        with self._lock:
            self._w.programs.add(start)
        status, detail = self._replay_backstage(run, screen, driver, workflow_id, start, run.inputs, name)
        self._library.note_replay(workflow_id, status in ("ok", "held", "ended", "login"))
        if status == "cancelled":
            raise LiveCancelled
        if status == "login" and self._plan is not None:
            run.lead = [f"打开 {start}", login_note(name, detail)]
            return self._agent(run, held, stop)
        blocked = status == "ended" and control.HELD_UP in detail
        if (blocked or (status == "ok" and not detail)) and self._plan is not None:
            run.lead = [f"打开 {start}", result_note(name, f"{detail}。" if blocked else "")]
            walked = len(run.steps)
            ending = {**self._agent(run, held, stop), "workflow_id": workflow_id}
            # 还停在验证上、也没试过别的办法：话说对了，但事没做成，不标「完成」
            if ending.get("note") and len(run.steps) == walked and self._held_up(driver):
                return {"status": "failed", "error": ending["note"], "hint": ""}
            return ending
        if status == "ok":
            return {"note": detail or f"「{name}」的步骤走完了。", "workflow_id": workflow_id}
        return {"status": "failed", "error": detail or f"「{name}」没做完。", "hint": ""}

    @staticmethod
    def _held_up(driver: Driver) -> str:
        """画面停在「安全验证」「操作太频繁」上：回放刚走完时网页可能还没打开，交差时再看一次。"""
        try:
            top = (driver.frame() or (0.0, 0.0, 0.0, 0.0))[1] + control.TOP_BAR
            shown = [(text, driver.rect(ref)) for ref, text in driver.elements()]
            return control.blocked_line(text for text, at in shown if at is None or at[1] + at[3] / 2 >= top)
        except LiveError:  # 窗口已经关了
            return ""

    def _replay_backstage(self, run: Run, screen: Rect, driver: Driver, workflow_id: str, app: str, inputs: dict,
                          name: str = "") -> tuple[str, str]:
        """在虚拟屏里回放存好的步骤，不用模型。每一步在思考链上照常显示，下面写着照哪个工作流、第几步。"""
        try:
            all_labels = [self._fill(label, inputs) for label in self._library.labels(workflow_id)]
        except LiveError as e:
            return "failed", str(e)
        labels, total = iter(all_labels), len(all_labels)
        current: dict = {"n": 0}

        def begin(action: str = "") -> Step:
            current["n"] += 1
            note = f"{REPLAY_MARK}{name or '存好的工作流'}" + (f" · {current['n']}/{total}" if current["n"] <= total else "")
            current["step"] = self._begin(run, next(labels, "下一步"), note, action)
            return current["step"]

        def aim(x: float, y: float) -> float:
            return self._mark(begin("click"), screen, (x - 20, y - 20, 40, 40))

        def pressed() -> None:
            current["step"].hit = True
            self._touch()
            self._sleep(PRESS_GAP)

        def typing(ch: str) -> None:
            step = current.get("step")
            self._typed(begin() if step is None or step.action == "click" else step, ch)

        io = BackgroundIO(driver, aim, pressed, typing, sleep=self._sleep, on_key=lambda combo: begin())
        try:
            status, reason = self._library.replay(workflow_id, inputs, io, Gate(self._cancel, self._cancel_error), run.id)
        except LiveError as e:  # 回放对不上：交还模型，它看当前画面接着做
            return "failed", str(e)
        self._sleep(SETTLE)
        return status, reason

    def _worth_keeping(self, run: Run, rec: Recording, variables: dict, goal: str, done: list[str]) -> list[Recorded]:
        """只存做对了、下次还用得上的步骤：走错的、绕路的、只对这一次才对的都不要。"""
        steps = rec.fixed(variables, said=goal)
        if not self._tidy or not steps:
            return steps
        step = self._begin(run, "整理这次的步骤", "只留下次还能用的，走错的不存")
        keep = self._tidy(goal, [s.label for s in steps], tuple(done))
        kept = [steps[i - 1] for i in keep or []]
        dropped = len(steps) - len(kept)
        step.name = ("这次的步骤下次用不上，不存工作流" if not kept
                     else f"存 {len(kept)} 步，去掉 {dropped} 步" if dropped else f"这 {len(kept)} 步都存")
        self._touch()
        return kept

    def _open(self, run: Run, screen: Rect, target: Target) -> None:
        sx, sy, sw, sh = screen
        self._begin(run, "打开计算器", "先把计算器打开")
        target.open()
        step = self._begin(run, "放到虚拟屏", "搬到直播这块屏幕上，不占你的屏幕")
        win = target.move_to(sx + sw * 0.4, sy + sh * 0.2)
        with self._lock:
            step.at = ((win[0] - sx + win[2] / 2) / sw, (win[1] - sy + 14) / sh)
            self.version += 1
        self._sleep(PRESS_GAP)

    def _verify(self, run: Run, screen: Rect, target: Target, parts: tuple[str, str, str]) -> str:
        step = self._begin(run, "读取结果", "从屏幕上读出结果，确认算对了")
        shown, where = target.read()
        self._mark(step, screen, where)
        self._sleep(PRESS_GAP)
        if not same_number(shown, expected(*parts)):  # 只看屏幕真的显示了什么
            raise LiveError(f"按完了，但屏幕上显示的是「{shown or '空'}」，算得不对", "计算器可能没收到按键。再试一次。")
        return shown

    def _build(self, run: Run, screen: Rect, target: Target, parts: tuple[str, str, str]) -> dict:
        """没有能复用的：边做边录，确认算对了才保存。算式是变量，下次换内容就能复用。"""
        self._begin(run, f"新建工作流「{WORKFLOW_NAME}」", "接下来的每一步都录下来；算式会变，存成变量")
        self._open(run, screen, target)
        geo = target.geometry()
        reference = target.capture()
        scale = reference.shape[1] / geo.width
        x, y, w, h = target.locate("7")  # 页面锚点：数字键一直在、不会变
        anchor = (x - geo.x, y - geo.y, w, h)

        def press(label: str, key: str, think: str) -> Recorded:
            step = self._begin(run, label, think, "click")
            rx, ry, rw, rh = target.locate(key)
            self._sleep(self._mark(step, screen, (rx, ry, rw, rh)))
            self._check()
            shot = target.capture()
            lx, ly = rx - geo.x, ry - geo.y
            crop = shot[round(ly * scale):round((ly + rh) * scale), round(lx * scale):round((lx + rw) * scale)].copy()
            target.press(key)
            step.hit = True
            self._touch()
            self._sleep(PRESS_GAP)
            return Recorded(label, shot, (lx, ly, rw, rh), crop)

        recorded = [press("按 AC", "全部清除", "先清空，免得接着上次的算")]
        expr = "".join(parts)
        typing = self._begin(run, f"输入 {expr}", f"这是变化的部分，存成 {{{VARIABLE}}}")
        shot = target.capture()
        for ch in expr:
            self._check()
            target.type_char(ch)
            self._typed(typing, ch)
            self._sleep(TYPE_GAP)
        recorded.append(Recorded(f"输入 {{{VARIABLE}}}", shot, text=f"{{{VARIABLE}}}"))
        recorded.append(press("按 =", "等于", "按等号出结果"))
        shown = self._verify(run, screen, target, parts)
        self._begin(run, "保存工作流", "算对了才保存，下次填上算式就能复用")
        workflow_id = self._library.save_built(WORKFLOW_NAME, target.app_name(), geo, reference, anchor, recorded,
                                           description="用计算器算一个算式")
        return {"result": shown, "workflow_id": workflow_id,
                "note": f"算出来是 {shown}。工作流已保存，下次填上新的算式直接回放，不用再让模型操作。"}

    def _reuse(self, run: Run, screen: Rect, target: Target, workflow_id: str, parts: tuple[str, str, str]) -> dict:
        """有能复用的：填上变量，回放存下来的步骤，不需要模型。"""
        expr = "".join(parts)
        all_labels = [label.replace(f"{{{VARIABLE}}}", expr) for label in self._library.labels(workflow_id)]
        labels, total = iter(all_labels), len(all_labels)
        self._open(run, screen, target)
        current: dict = {"n": 0}

        def begin(action: str) -> Step:
            current["n"] += 1
            note = f"{REPLAY_MARK}{WORKFLOW_NAME}" + (f" · {current['n']}/{total}" if current["n"] <= total else "")
            step = self._begin(run, next(labels, "下一步"), note, action)
            current["step"] = step
            return step

        def aim(x: float, y: float) -> float:
            return self._mark(begin("click"), screen, (x - 20, y - 20, 40, 40))

        def pressed() -> None:
            current["step"].hit = True
            self._touch()
            self._sleep(PRESS_GAP)

        def typing(ch: str) -> None:
            step = current.get("step")
            if step is None or step.action == "click":  # 一步里打很多字，只记一次
                step = begin("")
            self._typed(step, ch)

        io = BackgroundIO(target, aim, pressed, typing, sleep=self._sleep)
        status, reason = self._library.replay(workflow_id, {VARIABLE: expr}, io, Gate(self._cancel, self._cancel_error),
                                              run.id)
        if status == "cancelled":
            raise LiveCancelled
        if status != "ok":
            raise LiveError(f"回放没成功：{reason}", "打开这个工作流看看哪一步出了问题。")
        shown = self._verify(run, screen, target, parts)
        return {"result": shown, "workflow_id": workflow_id,
                "note": f"算出来是 {shown}。复用了工作流「{WORKFLOW_NAME}」，只填了算式，没有用模型。"}


def replay_note(name: str, inputs: dict) -> str:
    """记一次回放，写明这次填了什么：模型靠它分清这次做没做，同样的内容不做第二遍。"""
    filled = "，".join(f"{k}={v}" for k, v in inputs.items())
    return f"回放工作流「{name}」（{filled}）"


MOVE_KEYS = {"up", "down", "left", "right", "arrowup", "arrowdown", "arrowleft", "arrowright", "w", "a", "s", "d", "space"}


MOVES_ONLY = 8  # 这么多步以上全是方向键：是这一局的走法，下次地图一变就不对，不存工作流，也省下整理和判断的时间


def just_moves(steps: list[Recorded]) -> bool:
    return len(steps) >= MOVES_ONLY and all(s.key.casefold() in MOVE_KEYS and not s.box for s in steps)


def uses(steps: list[Recorded], variable: str) -> bool:
    return any(f"{{{variable}}}" in s.text for s in steps)


# 发帖、评论、朋友圈：正文、配图、可见范围每次都不同，存下来的路会把这次的内容重放出去
ONE_OFF_NOTE = "这次是发一条新内容（帖子、评论、朋友圈），不用、也不存工作流：直接在画面上一步步做"


@tool("reuse_workflow")
def _do_reuse_workflow(rt, c: Turn) -> None:
    """复用现成的工作流：助手自己建的在虚拟屏里回放，别的交给工作流库跑。"""
    run, d, a, st = c.run, c.d, c.args, c.task
    done, held, stop = st.done, st.held, st.stop
    name, inputs = str(a.get("workflow", "")), a.get("inputs") or {}
    if run.one_off:
        done.append(ONE_OFF_NOTE)
        return
    filled = "，".join(f"{k}={v}" for k, v in inputs.items())
    step = rt._begin(run, f"用现有工作流「{name}」" + (f"（{filled}）" if filled else ""), d.think)
    backstage = rt._library.backstage(name)
    if backstage:  # 助手自己建的：在虚拟屏里回放，不动你的鼠标键盘
        workflow_used, app = backstage
        opened = False  # 程序、网站没打开的不算工作流失败：它的步骤还没走
        if st.driver is None:
            display, st.driver = rt._tools(held)
            st.screen = rt._show(run, held, stop, display, st.driver)
        try:
            rt._claim(app, st.driver)
            st.driver.open(rt._fill(app, inputs))  # 网页工作流的起始网址可以带变量（搜索结果页 ?wd={关键词}）
            opened = True
            place(st.driver, st.screen)
            st.ready = True
            with rt._lock:
                rt._w.programs.add(app)
            rt._wire(run, st.driver)  # 驱动可能是刚拿的（留着的屏上一件事的）：操作记到这件事上，录像才有声音和波纹
            status, detail = rt._replay_backstage(run, st.screen, st.driver, workflow_used, app, inputs, name)
        except LiveError as e:
            status, detail = "failed", str(e)
        if opened and status != "cancelled":
            rt._library.note_replay(workflow_used, status in ("ok", "held", "ended", "login"))
        st.used_workflow = workflow_used if status in ("ok", "held") else st.used_workflow
    else:
        status, detail = rt._library.run_workflow(name, inputs, rt._cancel, run.id)
    if status == "cancelled":
        raise LiveCancelled
    if status == "held":
        done.append(f"回放工作流「{name}」走到发送前停下了，还没发。先看当前画面：发给的对象、要发的内容都是用户说的，"
                    "再自己按发送；对象不对就别发，从当前画面改到对的地方再发")
        return
    if status == "login":
        done.append(login_note(name, detail))
        return
    if status != "ok":
        step.failed, step.think = True, detail
        rt._touch()
        done.append(f"回放工作流「{name}」到一半失败：{detail}。程序还开着，看当前画面接着做")
        return
    done.append(f"{replay_note(name, inputs)}：做完了" + (f"，读到：\n{planner.as_data(detail)}" if detail else ""))


@tool("create_workflow")
def _do_create_workflow(rt, c: Turn) -> None:
    """开始新建工作流：记下名字、变量和说明；说了要操作哪个程序就顺手打开。"""
    run, d, a, st = c.run, c.d, c.args, c.task
    if run.one_off:
        st.done.append(ONE_OFF_NOTE)
        return
    st.building, st.variables = str(a.get("name", "")), {k: str(v) for k, v in (a.get("inputs") or {}).items()}
    st.description = str(a.get("description", ""))
    rt._begin(run, f"新建工作流「{st.building}」", d.think)
    st.done.append(f"新建工作流「{st.building}」")
    app = str(a.get("app", ""))
    if app and "://" not in app and st.driver is None:  # 省一次问模型：要操作哪个程序已经说了
        st.driver, st.screen, st.ready = rt._open_program(run, app, f"先打开{app}", st.done, st.held, st.stop,
                                                          st.driver, st.screen, st.ready)


@tool("save_workflow")
def _do_save_workflow(rt, c: Turn) -> None:
    """存下新建的工作流：只存值得下次用的固定步骤；跨程序、要当场看画面的不存。"""
    run, d, st = c.run, c.d, c.task
    done, rec = st.done, st.rec
    if run.one_off:
        done.append(ONE_OFF_NOTE + "（不要说已保存）")
        st.building = None
        return
    step = rt._begin(run, f"保存工作流「{st.building}」", d.think)
    if not rec.steps or rec.mixed or rec.unreplayable:  # 只是打开一下、跨了程序、要当场看画面：没有能存的，不算失败
        step.name = ("这次操作了不止一个程序，不存工作流" if rec.mixed else
                     "这次有回放不了的动作（当场看画面、描线），不存工作流" if rec.unreplayable
                     else "这次只打开了程序，不用存工作流")
        rt._touch()
        done.append("没有存工作流（不要说已保存）")
        st.building = None
        return
    kept = rt._worth_keeping(run, rec, st.variables, "；".join([run.text, *st.steers]), done)
    if not kept:
        done.append("这次的步骤下次用不上，没有存工作流（不要说已保存）")
        st.building = None
        return
    try:
        st.saved_workflow = rt._library.save_built(
            st.building, rec.app, rec.geo, rec.reference, rec.anchor(st.driver), kept,
            variables=tuple(v for v in st.variables if uses(kept, v)), description=st.description)
        done.append(f"保存工作流「{st.building}」：存好了，用户在应用页能看到")
    except (LiveError, ValueError, OSError) as e:
        step.failed, step.think = True, str(e)
        rt._touch()
        done.append(f"保存工作流「{st.building}」失败：{e}")
    st.building = None


def missing_page(netcap, url: str, since: float) -> str:
    """这个网址服务器说没有（404 / 410）：告诉模型是网址不对，不是没加载完。抓包没开就不说。"""
    if netcap is None or not netcap.running:
        return ""
    want = url.split("#")[0].rstrip("/")
    for row in reversed(netcap.since(since)):
        if row.kind == "document" and row.url.split("#")[0].rstrip("/") == want:
            return MISSING_PAGE.format(status=row.status) if row.status in (404, 410) else ""
    return ""


# 网址常是凭记忆写的
MISSING_PAGE = ("（网站说这个网址不存在（{status}）：是网址不对，再等、刷新、重开都没用。"
                "从网站首页点进去，或者先 web_search 查到真的网址）")


@tool("open")
def _do_open(rt, c: Turn) -> None:
    """打开程序或网址（网址里的 {变量} 先填上）。"""
    run, d, a, st = c.run, c.d, c.args, c.task
    target = str(a.get("target", ""))
    if "://" in target:  # 网址里写了 {搜索词} 这样的变量：填上这次的内容再开，不然搜的是这几个字本身
        target = rt._fill(target, st.variables)
    asked_at = time.time()
    st.driver, st.screen, st.ready = rt._open_program(run, target, d.think, st.done, st.held, st.stop,
                                                      st.driver, st.screen, st.ready, borrow=bool(a.get("borrow")),
                                                      window=str(a.get("window") or ""), again=bool(a.get("again")),
                                                      new=bool(a.get("new")))
    if "://" in target and st.done and (gone := missing_page(getattr(rt, "netcap", None), target, asked_at)):
        st.done[-1] += gone
    if "://" in target and st.ready and "失败" not in st.done[-1]:
        st.acted = True  # 打开网址就是这次做的事：画面上的搜索结果不是上次留下的
        page = getattr(st.driver, "page_url", lambda: "")() or target
        kind = api_list.wanted_kind(run.text)  # 要读评论这类才等页面要数据，也只说这种
        if kind and (note := api_list.summary(getattr(rt, "netcap", None), page, api_list.wall_start(run),
                                              kind=kind)):
            st.done[-1] += note  # 内容已经在接口里了：模型直接 read_all，不用一轮轮滚过去找
