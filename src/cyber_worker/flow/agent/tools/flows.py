"""流程：复用、新建、保存、后台回放"""

from __future__ import annotations

import threading
from decimal import Decimal, DivisionByZero, InvalidOperation

from cyber_worker.flow.agent.background_io import (
    BackgroundIO,
    _Gate,
)
from cyber_worker.flow.agent.base import (
    VARIABLE,
    Driver,
    LiveCancelled,
    LiveError,
    Recorded,
    Rect,
    Target,
)
from cyber_worker.flow.agent.common import (
    PRESS_GAP,
    SETTLE,
)
from cyber_worker.flow.agent.recording import (
    _Recording,
)
from cyber_worker.flow.agent.state import (
    Run,
    Step,
)
from cyber_worker.flow.agent.tools.screen import (
    TYPE_GAP,
    place,
)

FLOW_NAME = "计算器算术"


REPLAY_MARK = "⟲ "  # 照存好的流程做的那一步：页面把它画成回放图标，后面是流程名和进度（计算器算术 · 3/3）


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


class FlowTools:
    """LiveRunner 的一部分（mixin）：流程：复用、新建、保存、后台回放"""

    def _named(self, run: Run, held: dict, stop: threading.Event) -> dict:
        """点名要跑的流程：在虚拟屏里照存好的步骤回放（判断、结束照流程走），每一步照常上思考链。"""
        with self._lock:
            run.task = True
            self.version += 1
        name = run.flow
        found = self._library.backstage(name)
        if found is None:
            raise LiveError(f"没有叫「{name}」的流程", "到应用页看看它还在不在。")
        flow_id, start = found
        self._begin(run, f"用现有流程「{name}」", "照存好的步骤做").hit = True
        display, driver = self._tools(held)
        self._wire(run, driver)
        screen = self._show(run, held, stop, display, driver)
        self._claim(start, driver)
        driver.open(start)
        place(driver, screen)
        with self._lock:
            self._w.programs.add(start)
        status, detail = self._replay_backstage(run, screen, driver, flow_id, start, {}, name)
        self._library.note_replay(flow_id, status in ("ok", "held", "ended"))
        if status == "cancelled":
            raise LiveCancelled
        if status == "ok":
            return {"note": detail or f"「{name}」做完了。", "flow_id": flow_id}
        return {"status": "failed", "error": detail or f"「{name}」没做完。", "hint": ""}

    def _replay_backstage(self, run: Run, screen: Rect, driver: Driver, flow_id: str, app: str, inputs: dict,
                          name: str = "") -> tuple[str, str]:
        """在虚拟屏里回放存好的步骤，不用模型。每一步在思考链上照常显示，下面写着照哪个流程、第几步。"""
        try:
            all_labels = [self._fill(label, inputs) for label in self._library.labels(flow_id)]
        except LiveError as e:
            return "failed", str(e)
        labels, total = iter(all_labels), len(all_labels)
        current: dict = {"n": 0}

        def begin(action: str = "") -> Step:
            current["n"] += 1
            note = f"{REPLAY_MARK}{name or '存好的流程'}" + (f" · {current['n']}/{total}" if current["n"] <= total else "")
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
            status, reason = self._library.replay(flow_id, inputs, io, _Gate(self._cancel, self._cancel_error))
        except LiveError as e:  # 回放对不上：交还模型，它看当前画面接着做
            return "failed", str(e)
        self._sleep(SETTLE)
        return status, reason

    def _worth_keeping(self, run: Run, rec: _Recording, variables: dict, goal: str, done: list[str]) -> list[Recorded]:
        """只存做对了、下次还用得上的步骤：走错的、绕路的、只对这一次才对的都不要。"""
        steps = rec.fixed(variables)
        if not self._tidy or not steps:
            return steps
        step = self._begin(run, "整理这次的步骤", "只留下次还能用的，走错的不存")
        keep = self._tidy(goal, [s.label for s in steps], tuple(done))
        kept = [steps[i - 1] for i in keep or []]
        dropped = len(steps) - len(kept)
        step.name = ("这次的步骤下次用不上，不存流程" if not kept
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
        self._begin(run, f"新建流程「{FLOW_NAME}」", "接下来的每一步都录下来；算式会变，存成变量")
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
        self._begin(run, "保存流程", "算对了才保存，下次填上算式就能复用")
        flow_id = self._library.save_built(FLOW_NAME, target.app_name(), geo, reference, anchor, recorded)
        return {"result": shown, "flow_id": flow_id,
                "note": f"算出来是 {shown}。流程已保存，下次填上新的算式直接回放，不用再让模型操作。"}

    def _reuse(self, run: Run, screen: Rect, target: Target, flow_id: str, parts: tuple[str, str, str]) -> dict:
        """有能复用的：填上变量，回放存下来的步骤，不需要模型。"""
        expr = "".join(parts)
        all_labels = [label.replace(f"{{{VARIABLE}}}", expr) for label in self._library.labels(flow_id)]
        labels, total = iter(all_labels), len(all_labels)
        self._open(run, screen, target)
        current: dict = {"n": 0}

        def begin(action: str) -> Step:
            current["n"] += 1
            note = f"{REPLAY_MARK}{FLOW_NAME}" + (f" · {current['n']}/{total}" if current["n"] <= total else "")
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
        status, reason = self._library.replay(flow_id, {VARIABLE: expr}, io, _Gate(self._cancel, self._cancel_error))
        if status == "cancelled":
            raise LiveCancelled
        if status != "ok":
            raise LiveError(f"回放没成功：{reason}", "打开这个流程看看哪一步出了问题。")
        shown = self._verify(run, screen, target, parts)
        return {"result": shown, "flow_id": flow_id,
                "note": f"算出来是 {shown}。复用了流程「{FLOW_NAME}」，只填了算式，没有用模型。"}
