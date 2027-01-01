"""助手用的工作流库：按名字找工作流、保存新建的工作流、填上变量后回放。

存下来的就是普通工作流：固定步骤 + {变量}。回放跑的就是这些步骤，编辑器里看到的、改的也是它们。
"""

from __future__ import annotations

import re
import threading
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime

from cyber_worker.adapters.screen_adapter import operation_of
from cyber_worker.automation.anchors import add_anchor, save_target_crop, shots_dir
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.live import MISSES_OFF, MISSES_REST, VARIABLE, LiveError, Recorded, Rect
from cyber_worker.automation.runner import RunStatus
from cyber_worker.automation.schema import Click, Drag, Hover, Key, Read, Scroll, TypeText, Wait, Window, Workflow
from cyber_worker.automation.screenshot.storage import write_image
from cyber_worker.automation.step_label import step_label
from cyber_worker.automation.vision.fingerprint import PageBook
from cyber_worker.engine.ports.platform import Operation
from cyber_worker.studio.state import platform_slug, safe_stem

SEND_WORD = re.compile(r"发送|发布|发表|send", re.I)  # 这一步把东西发出去：回放到这里要停

def _gesture_step(sid: str, rec: Recorded, shot: str):
    """双击、右键、悬停、拖动、滚动存成普通步骤：编辑器里看到的就是它们。"""
    g = rec.gesture
    common = {"id": sid, "note": rec.label, "shot": shot}
    if g["kind"] == "wait":
        return Wait(seconds=g["seconds"], **common)
    x, y = g["at"]
    if g["kind"] == "read":
        return Read(x=0, y=0, w=g["size"][0], h=g["size"][1], **common)
    if g["kind"] == "click":
        return Click(x=x, y=y, locate="coord", button=g["button"], count=g["count"], hold=g["hold"],
                     modifiers=g["modifiers"], **common)
    if g["kind"] == "hover":
        return Hover(x=x, y=y, locate="coord", seconds=1.0, **common)
    if g["kind"] == "drag":
        return Drag(x=x, y=y, x2=g["to"][0], y2=g["to"][1], **common)
    amount = g.get("amount", 5)
    direction = g.get("direction", "down")
    return Scroll(x=x, y=y, dy={"up": -amount, "down": amount}.get(direction, 0),  # 工作流里正数向下、向右
                  dx={"left": -amount, "right": amount}.get(direction, 0), **common)


class StudioLibrary:
    def __init__(self, st) -> None:
        self._st = st

    def find(self, name: str) -> str | None:
        """找能复用的工作流。之前版本建的没有变量，没法换算式：跳过它，由助手重新建，旧工作流不动。"""
        same = re.compile(re.escape(name) + r"(-\d+)?")
        for item in self._st.list_workflows():
            usable = same.fullmatch(item["name"]) and not item["draft"]
            if usable and VARIABLE in self._st.load(item["id"]).variables:
                return item["id"]
        return None

    def backstage(self, name: str) -> tuple[str, str] | None:
        """助手自己建的工作流在虚拟屏里回放；你录的工作流照常用真实鼠标键盘。"""
        for item in self._st.list_workflows():
            if item["name"] == name and not item["draft"]:
                workflow = self._st.load(item["id"])
                start = workflow.start_url or workflow.window.app  # 网页上的工作流：先打开那个网址
                return (item["id"], start) if workflow.backstage or VARIABLE in workflow.variables else None
        return None

    def save_built(self, name: str, app: str, geo: WindowGeometry, reference, anchor: Rect,
                   steps: list[Recorded], *, variables: tuple[str, ...] = (VARIABLE,), description: str = "") -> str:
        st = self._st
        scale = geo.scale
        platform = platform_slug(app)
        page = app  # 页面名：这个程序的窗口
        base = safe_stem(name)
        stem = st.unique_stem(platform, base)
        name += stem[len(base):]  # 同名就加 -2，文件名和显示名一致
        name = name.strip()
        path = st.root / platform / "workflows" / f"{stem}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_image(path.with_suffix(".png"), reference)
        built = []
        for i, rec in enumerate(steps, start=1):
            sid = f"s{i:02d}"
            shot = f"{shots_dir(path)}/{sid}.png"
            write_image(path.parent / shot, rec.shot)
            if rec.gesture:
                built.append(_gesture_step(sid, rec, shot))
            elif rec.key:
                built.append(Key(id=sid, combo=rec.key, note=rec.label, shot=shot))
            elif rec.box is not None and rec.crop is None:  # 输入框：按位置点
                x, y, w, h = rec.box
                built.append(Click(id=sid, x=x + w / 2, y=y + h / 2, locate="coord", note=rec.label, shot=shot))
            elif rec.crop is not None:
                x, y, w, h = rec.box
                target = save_target_crop(path, sid, rec.crop, (x, y, w, h), scale)
                built.append(Click(id=sid, x=x + w / 2, y=y + h / 2, locate="image", target=target,
                                   note=rec.label, shot=shot, sends=bool(SEND_WORD.search(rec.label))))
            else:
                built.append(TypeText(id=sid, text=rec.text, clear_first=False, expected_page=page,
                                      note=rec.label, shot=shot))
        notes = {VARIABLE: "要算的式子，如 12×8"}
        Workflow(name=name, description=description, platform=platform, backstage=True,
             window=Window(app=app, width=round(geo.width), height=round(geo.height), scale=scale),
             reference=path.with_suffix(".png").name, variables=list(variables),
             variable_notes={v: notes[v] for v in variables if v in notes}, steps=built).dump(path)
        add_anchor(path, page, anchor, reference, scale)  # 输入之前要核对页面，和手工录的工作流一样
        return st.workflow_id(path)

    def operations(self, said: str = "") -> list[Operation]:
        """模型能复用的工作流：你录的和助手建的都算。连着失败停用的先不给，除非话里（said）点了它的名、或者停用够久了。"""
        def usable(f: Workflow) -> bool:
            if f.misses < MISSES_OFF or f.name in said or f.missed_at is None:
                return True
            return (datetime.now() - datetime.fromisoformat(f.missed_at)).total_seconds() >= MISSES_REST

        workflows = (self._st.load(item["id"]) for item in self._st.list_workflows() if not item["draft"])
        return [operation_of(f) for f in workflows if usable(f)]

    def discard(self, workflow_id: str) -> None:
        """这次没办成：刚存的工作流不留，应用页也不显示。"""
        self._st.delete(workflow_id)

    def note_replay(self, workflow_id: str, ok: bool) -> None:
        workflow = self._st.load(workflow_id)
        misses = 0 if ok else workflow.misses + 1
        if misses != workflow.misses:
            workflow.misses = misses
            workflow.missed_at = None if ok else datetime.now().isoformat(timespec="seconds")
            workflow.dump(self._st.workflow_path(workflow_id))

    def run_workflow(self, name: str, inputs: dict[str, str], cancelled: threading.Event, task: str = "") -> tuple[str, str]:
        """和点「执行」一样：排队、等你停手、用真实的鼠标键盘、进审计，你一动就停。"""
        st = self._st
        workflow_id = next((i["id"] for i in st.list_workflows() if i["name"] == name and not i["draft"]), None)
        if workflow_id is None:
            return "failed", f"没有叫「{name}」的工作流"
        workflow, path = st.load(workflow_id), st.workflow_path(workflow_id)
        pages = PageBook.load(workflow.pages_path) if workflow.pages_path else None
        fut = st.app.executor.submit(
            lambda gate: st.app.runner.run(workflow, pages=pages, variables=inputs, gate=gate, platform=path.parent.parent.name,
                                           task=task),
            resume_after_idle_sec=st.run_idle_sec)
        while True:
            try:
                result = fut.result(timeout=0.2)
                break
            except FutureTimeout:
                if cancelled.is_set():
                    st.app.executor.panic()
            except Exception as e:  # noqa: BLE001 —— 急停、你动了鼠标：都是这次没跑完
                return ("cancelled" if cancelled.is_set() else "failed"), str(e)
        if result.status == RunStatus.OK:
            read = " / ".join(getattr(b, "text", str(b)) for r in result.reads for b in r.blocks)
            return "ok", read[:800]
        return ("cancelled" if result.status == RunStatus.CANCELLED else "failed"), result.reason

    def labels(self, workflow_id: str) -> list[str]:
        workflow = self._st.load(workflow_id)
        self._check_current(workflow)
        # 只列真动手的：等待、读取、判断、结束这些不动鼠标键盘，回放时不占思考链上的一步
        return [step_label(s) for s in workflow.steps if isinstance(s, (Click, Hover, Drag, TypeText, Key))]

    @staticmethod
    def _check_current(workflow: Workflow) -> None:
        if not workflow.backstage and VARIABLE not in workflow.variables:
            raise LiveError(f"工作流「{workflow.name}」是旧版本，没有变量", "到应用页删掉这个工作流，再说一次，助手会重新建。")

    def replay(self, workflow_id: str, variables: dict[str, str], io, gate, task: str = "") -> tuple[str, str]:
        st = self._st
        path = st.workflow_path(workflow_id)
        workflow = st.load(workflow_id)
        self._check_current(workflow)
        pages = PageBook.load(workflow.pages_path) if workflow.pages_path else None
        app = st.app
        runner = type(app.runner)(io, app.storage, app.audit, ocr=app.runner.ocr, typo_prob=0, llm=app.runner.llm)
        sends = any(getattr(s, "sends", False) for s in workflow.steps)
        # 会发出去的工作流走到「发送」前就停：回放不看是发给谁的，发不发要模型看过画面再定
        result = runner.run(workflow, pages=pages, variables=variables, gate=gate, platform=path.parent.parent.name,
                            dry_run=sends, task=task)
        if result.login:
            return "login", result.reason
        if result.ended:  # 工作流自己的「结束」：好的结束算做完，有问题的结束照实说，都不算回放对不上
            return ("ok" if result.status == RunStatus.OK else "ended"), result.reason
        if result.status == RunStatus.OK:
            return "ok", ""
        if result.status == RunStatus.DRY_RUN_STOPPED:
            return "held", ""
        return ("cancelled" if result.status == RunStatus.CANCELLED else "failed"), result.reason
