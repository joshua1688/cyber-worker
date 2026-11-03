"""助手用的流程库：按名字找流程、保存新建的流程、填上变量后回放。

存下来的就是普通流程：固定步骤 + {变量}。回放跑的就是这些步骤，编辑器里看到的、改的也是它们。
"""

from __future__ import annotations

from cyber_worker.flow.anchors import add_anchor, save_target_crop, shots_dir
from cyber_worker.flow.io.base import WindowGeometry
from cyber_worker.flow.live import VARIABLE, LiveError, Recorded, Rect
from cyber_worker.flow.runner import RunStatus
from cyber_worker.flow.schema import Click, Flow, TypeText, Wait, Window
from cyber_worker.flow.screenshot.storage import write_image
from cyber_worker.flow.vision.fingerprint import PageBook
from cyber_worker.studio.state import platform_slug, safe_stem

PAGE = "计算器"


class StudioLibrary:
    def __init__(self, st) -> None:
        self._st = st

    def find(self, name: str) -> str | None:
        for item in self._st.list_flows():
            if item["name"] == name and not item["draft"]:
                return item["id"]
        return None

    def save_built(self, name: str, app: str, geo: WindowGeometry, reference, anchor: Rect,
                   steps: list[Recorded]) -> str:
        st = self._st
        scale = geo.scale
        platform = platform_slug(app)
        stem = st.unique_stem(platform, safe_stem(name))
        path = st.root / platform / "flows" / f"{stem}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_image(path.with_suffix(".png"), reference)
        built = []
        for i, rec in enumerate(steps, start=1):
            sid = f"s{i:02d}"
            shot = f"{shots_dir(path)}/{sid}.png"
            write_image(path.parent / shot, rec.shot)
            if rec.crop is not None:
                x, y, w, h = rec.box
                target = save_target_crop(path, sid, rec.crop, (x, y, w, h), scale)
                built.append(Click(id=sid, x=x + w / 2, y=y + h / 2, locate="image", target=target,
                                   note=rec.label, shot=shot))
            else:
                built.append(TypeText(id=sid, text=rec.text, clear_first=False, expected_page=PAGE,
                                      note=rec.label, shot=shot))
        Flow(name=name, description="用计算器算一个算式", platform=platform,
             window=Window(app=app, width=round(geo.width), height=round(geo.height), scale=scale),
             reference=path.with_suffix(".png").name, variables=[VARIABLE],
             variable_notes={VARIABLE: "要算的式子，如 12×8"}, steps=built).dump(path)
        add_anchor(path, PAGE, anchor, reference, scale)  # 输入之前要核对页面，和手工录的流程一样
        return st.flow_id(path)

    def labels(self, flow_id: str) -> list[str]:
        flow = self._st.load(flow_id)
        self._check_current(flow)
        return [s.note or s.id for s in flow.steps if not isinstance(s, Wait)]

    @staticmethod
    def _check_current(flow: Flow) -> None:
        if VARIABLE not in flow.variables:
            raise LiveError(f"流程「{flow.name}」是旧版本，没有变量", "到应用页删掉这个流程，再说一次，助手会重新建。")

    def replay(self, flow_id: str, variables: dict[str, str], io, gate) -> tuple[str, str]:
        st = self._st
        path = st.flow_path(flow_id)
        flow = st.load(flow_id)
        self._check_current(flow)
        pages = PageBook.load(flow.pages_path) if flow.pages_path else None
        app = st.app
        runner = type(app.runner)(io, app.storage, app.audit, ocr=app.runner.ocr, typo_prob=0)
        result = runner.run(flow, pages=pages, variables=variables, gate=gate, platform=path.parent.parent.name)
        if result.status == RunStatus.OK:
            return "ok", ""
        return ("cancelled" if result.status == RunStatus.CANCELLED else "failed"), result.reason
