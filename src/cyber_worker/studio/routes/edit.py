"""工作流的增删改查、页面锚点。"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ValidationError

from cyber_worker.automation.anchors import (
    add_anchor,
    auto_page,
    remove_anchor,
    replace_frame,
    restore_pages,
    save_reference,
    save_target,
)
from cyber_worker.automation.io.base import CalibrationError
from cyber_worker.automation.locator.text import in_points, matches, usable, volatile
from cyber_worker.automation.recorder import is_studio_title
from cyber_worker.automation.schema import MAIN, Click, Hover, Target, Window, Workflow
from cyber_worker.automation.screenshot.storage import read_image, write_image
from cyber_worker.automation.vision.ocr import OcrUnavailable
from cyber_worker.automation.vision.read import read_region, suggest_region
from cyber_worker.studio.state import (
    Studio,
    check_name,
    platform_slug,
    renamed,
    safe_stem,
    window_json,
)

router = APIRouter(prefix="/api")


def studio(request: Request) -> Studio:
    return request.app.state.studio


class NewWorkflow(BaseModel):
    name: str  # 随便写，可以是中文
    app: str
    title: str | None = None
    width: int
    height: int
    platform: str | None = None  # 不填就按程序名生成


class NewAnchor(BaseModel):
    page: str
    x: float
    y: float
    w: float
    h: float
    frame: str = "latest"  # 从哪一帧截：reference / latest / step（某一步录制时的画面）
    win: str | None = None  # 哪个窗口的画面（None = 主窗口）
    step_id: str | None = None  # frame=step 时：哪一步的画面


class WorkflowMeta(BaseModel):
    name: str | None = None
    description: str | None = None


class AutoPage(BaseModel):
    step_id: str


class NewTarget(BaseModel):
    step_id: str
    x: float
    y: float
    w: float
    h: float
    frame: str = "latest"
    win: str | None = None
    shot_of: str | None = None  # frame=step 时：用哪一步的画面框（默认就是这一步）


@router.get("/workflows")
def list_workflows(request: Request):
    return studio(request).list_workflows()


def _is_studio(w) -> bool:
    return is_studio_title(w.title)


def _shared_apps(items) -> set[str]:
    seen, shared = set(), set()
    for w in items:
        key = w.app.lower()
        (shared if key in seen else seen).add(key)
    return shared


@router.get("/windows")
def windows(request: Request):
    """当前打开的窗口（含最小化的），新建工作流时点选。"""
    st = studio(request)
    items = [w for w in st.app.io.list_windows() if not _is_studio(w)]
    shared = _shared_apps(items)
    return [window_json(w, shared) for w in items]


PICK_TIMEOUT = 20.0


@router.post("/windows/pick")
def pick_window(request: Request):
    """等用户去点一下目标窗口，返回那个窗口。点到 studio 自己不算，继续等。"""
    st = studio(request)
    if st.recording or st.app.executor.busy:
        raise HTTPException(409, "正在执行或录制，稍后再试")
    deadline = time.monotonic() + PICK_TIMEOUT
    while (left := deadline - time.monotonic()) > 0:
        pos = st.app.wait_click(left)
        if pos is None:
            break
        w = st.app.io.window_at(*pos)
        if w and not _is_studio(w):
            items = [x for x in st.app.io.list_windows() if not _is_studio(x)]
            return window_json(w, _shared_apps([*items, w] if w not in items else items))
    raise HTTPException(408, f"{PICK_TIMEOUT:.0f} 秒内没有点到其他窗口，再试一次")


@router.post("/workflows")
def create_workflow(body: NewWorkflow, request: Request):
    """新建空白工作流：校准窗口并截一张参考图，之后录制或手动添加步骤。"""
    st = studio(request)
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "给工作流起个名字")
    platform = check_name(body.platform.strip(), "应用名") if body.platform else platform_slug(body.app)
    # 先建成草稿：用户点「保存」才进工作流库
    folder = st.drafts / platform / "workflows"
    base = safe_stem(name)
    stem = st.unique_stem(platform, base)  # 重名自动加序号，不打断用户
    name = renamed(name, base, stem)
    path = folder / f"{stem}.yaml"
    window = Window(app=body.app, title=body.title or None, width=body.width, height=body.height)
    if st.app.executor.busy or st.recording:
        raise HTTPException(409, "正在执行或录制，稍后再试")
    try:
        geo = st.app.io.calibrate(window)
    except CalibrationError as e:
        raise HTTPException(400, str(e)) from e
    path.parent.mkdir(parents=True, exist_ok=True)
    write_image(path.with_suffix(".png"), st.app.io.capture(geo))
    window.scale = geo.scale
    Workflow(name=name, platform=platform, window=window,
           reference=path.with_suffix(".png").name, steps=[]).dump(path)
    return st.describe(st.workflow_id(path))


@router.get("/workflows/{workflow_id:path}/detail")
def get_workflow(workflow_id: str, request: Request):
    return studio(request).describe(workflow_id)


@router.put("/workflows/{workflow_id:path}/detail")
async def save_workflow(workflow_id: str, request: Request):
    st = studio(request)
    path = st.workflow_path(workflow_id)
    try:
        workflow = Workflow.model_validate(await request.json())
    except ValidationError as e:
        raise HTTPException(422, [{"loc": err["loc"], "msg": err["msg"]} for err in e.errors()]) from e
    workflow.renumber()  # 增删、挪动步骤后编号跟着位置走：界面、日志、审计里的「第 N 步」一致
    old = Workflow.load(path)
    st.rename_runs(old.name, workflow.name, path.parent.parent.name)  # 在工作流设置里改了名：以前的运行记录跟着改
    if workflow.auto and workflow.auto.on and not (old.auto and old.auto.on):
        st.forget_auto(path, workflow)  # 自动运行重新打开：读到哪了清掉，关着那阵的内容不算新的
    workflow.dump(path)
    restore_pages(Workflow.load(path))  # 撤销重新录制：旧步骤用到的页面被清出去了，放回来
    return st.describe(workflow_id)


@router.patch("/workflows/{workflow_id:path}/meta")
def update_meta(workflow_id: str, body: WorkflowMeta, request: Request):
    """应用首页卡片上改名、写说明（不用打开编辑器）。"""
    return studio(request).update_meta(workflow_id, name=body.name, description=body.description)


@router.delete("/workflows/{workflow_id:path}/detail")
def delete_workflow(workflow_id: str, request: Request):
    st = studio(request)
    if st.recording and st.recording.workflow_id == workflow_id:
        raise HTTPException(409, "正在录制这个工作流，先停止录制")
    st.delete(workflow_id)
    return {"ok": True}


@router.post("/workflows/{workflow_id:path}/commit")
def commit_workflow(workflow_id: str, request: Request):
    """把草稿保存进工作流库。"""
    st = studio(request)
    if st.recording and st.recording.workflow_id == workflow_id:
        raise HTTPException(409, "正在录制这个工作流，先停止录制")
    return st.describe(st.commit(workflow_id))


@router.post("/workflows/{workflow_id:path}/capture")
def capture(workflow_id: str, request: Request, win: str | None = None, replace: bool = False,
            step_id: str | None = None):
    """校准窗口并截取当前画面，用来对照坐标、框选锚点。win：工作流里的哪个窗口（默认主窗口）。
    这个窗口还没有参考图（比如以前录的工作流，聊天窗口没存过）就顺便存成它的参考图。
    replace：用这一张换掉画布上的「录制画面」（录错了的时候）：给了 step_id 换那一步的，否则换这个窗口显示的那张。"""
    st = studio(request)
    path = st.workflow_path(workflow_id)
    workflow = Workflow.load(path)
    win = None if win in (None, MAIN) else win
    if st.app.executor.busy or st.recording:
        raise HTTPException(409, "正在执行或录制，稍后再试")
    try:
        geo = st.app.io.calibrate(workflow.window_for(win), avoid=workflow.other_titles(win))
    except (CalibrationError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    img = st.app.io.capture(geo)
    st.set_latest(workflow_id, win, img, geo.scale)
    replaced = None
    if replace:
        try:
            replaced = replace_frame(path, workflow, win, img, step_id)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        workflow.dump(path)
    else:
        ref = workflow.reference_for(win)
        if ref is None or not ref.exists():
            save_reference(path, workflow, win, img)
            workflow.dump(path)
    out = st.describe(workflow_id)
    if replaced is not None:
        out["replaced_steps"] = replaced
    return out


def _frame(st, workflow_id: str, workflow: Workflow, which: str, win: str | None, step_id: str | None = None):
    """画面上显示的那一帧：(图, 缩放, 窗口键)。win：哪个窗口（None = 主窗口）；which=step 时用 step_id 那一步的画面。"""
    if which == "step":
        step = next((s for s in workflow.steps if s.id == step_id), None)
        if step is None or not step.shot or not (workflow.base_dir / step.shot).exists():
            raise HTTPException(400, "这一步没有录制时的画面：切到「当前画面」，点「截图」截一张再框")
        return read_image(workflow.base_dir / step.shot), workflow.window_for(step.win).scale, step.win
    win = None if win in (None, MAIN) else win
    try:
        window = workflow.window_for(win)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if which == "reference":
        ref = workflow.shown_reference(win)
        if ref is None or not ref.exists():
            raise HTTPException(400, "这个窗口还没有画面：把它打开，点画面上方的「截图」截一张")
        return read_image(ref), window.scale, win
    frame = st.latest.get(workflow_id, {}).get(win or MAIN)
    if frame is None:
        raise HTTPException(400, "还没有当前画面：先点画面上方的「截图」截一张，再在画面上框选")
    return read_image(frame.path), frame.scale, win


@router.post("/workflows/{workflow_id:path}/anchors")
def create_anchor(workflow_id: str, body: NewAnchor, request: Request):
    st = studio(request)
    path = st.workflow_path(workflow_id)
    workflow = Workflow.load(path)
    img, scale, win = _frame(st, workflow_id, workflow, body.frame, body.win, body.step_id)
    try:
        add_anchor(path, body.page, (body.x, body.y, body.w, body.h), img, scale, win)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return st.describe(workflow_id)


@router.post("/workflows/{workflow_id:path}/auto-page")
def create_auto_page(workflow_id: str, body: AutoPage, request: Request):
    """步骤上「自动选一个」：替这一步选好「在哪个画面执行」（沿用对得上的页面，或从录制画面里挑一块新建）。"""
    st = studio(request)
    path = st.workflow_path(workflow_id)
    workflow = Workflow.load(path)
    step = next((s for s in workflow.steps if s.id == body.step_id), None)
    frame = st.latest.get(workflow_id, {}).get(step.win or MAIN) if step is not None else None
    try:
        got = auto_page(path, body.step_id, read_image(frame.path) if frame is not None else None)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {**st.describe(workflow_id), "auto_page": got}


def follow_target(step: Click | Hover, box: Target) -> None:
    """序号跟着定位走：重新框了目标图，点击位置不在框里就移到框的正中间（在框里的不动，保留录制时点的位置）。
    规则同编辑器 followTarget。"""
    if not (box.x <= step.x <= box.x + box.w and box.y <= step.y <= box.y + box.h):
        step.x, step.y = round(box.x + box.w / 2, 1), round(box.y + box.h / 2, 1)


@router.post("/workflows/{workflow_id:path}/targets")
def set_target(workflow_id: str, body: NewTarget, request: Request):
    """在画面上框一块，作为这个点击 / 悬停步骤「按图找」的目标图（重新框选、或者给固定坐标的补一张）。"""
    st = studio(request)
    path = st.workflow_path(workflow_id)
    workflow = Workflow.load(path)
    step = next((s for s in workflow.steps if s.id == body.step_id), None)
    if not isinstance(step, (Click, Hover)):
        raise HTTPException(400, "只有点击、悬停步骤可以按图找")
    img, scale, win = _frame(st, workflow_id, workflow, body.frame, body.win, body.shot_of or body.step_id)
    if (win or None) != (step.win or None):
        raise HTTPException(400, "画面上不是这一步所在的窗口：先切到那个窗口截一张，再框选")
    try:
        target = save_target(path, step.id, img, (body.x, body.y, body.w, body.h), scale)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if step.target is not None:  # 保留用户调过的等待时间和灵敏度
        target.timeout, target.threshold = step.target.timeout, step.target.threshold
    step.target, step.use_target = target, True
    follow_target(step, target)
    workflow.dump(path)
    return st.describe(workflow_id)


@router.get("/workflows/{workflow_id:path}/texts")
def read_texts(workflow_id: str, request: Request, frame: str = "latest", win: str | None = None,
               step_id: str | None = None, text: str = "", match: str = "exact"):
    """认出画面上的字（画布上标出来、点一段换成按它找）。给了 text：hits 是对得上的那几段的下标（「试找」）。"""
    st = studio(request)
    workflow = Workflow.load(st.workflow_path(workflow_id))
    img, scale, win = _frame(st, workflow_id, workflow, frame, win, step_id)
    ocr = getattr(st.app.runner, "ocr", None)
    if ocr is None:
        raise HTTPException(503, "没有配置文字识别")
    try:
        boxes = in_points(ocr.read(img), scale)
    except OcrUnavailable as e:
        raise HTTPException(503, str(e)) from e
    hits = [i for i, b in enumerate(boxes) if text and matches(b, text, match)]
    # usable：能拿来找（不是时间、未读数，也不是把头像认成的「0」）；画布上只框这些，也只能点这些
    return {"win": win or MAIN, "hits": hits,
            "boxes": [{"text": b.text, "x": b.x, "y": b.y, "w": b.w, "h": b.h, "usable": usable(b.text)} for b in boxes]}


class ReadPreview(BaseModel):
    x: float
    y: float
    w: float
    h: float
    frame: str = "latest"
    win: str | None = None
    step_id: str | None = None


@router.post("/workflows/{workflow_id:path}/read-preview")
def read_preview(workflow_id: str, body: ReadPreview, request: Request):
    """「读取」步骤的「试读」：在画面上读一遍框出的那块，读到什么给界面看（分栏、合段，和执行时读到的一样）。"""
    st = studio(request)
    workflow = Workflow.load(st.workflow_path(workflow_id))
    img, scale, win = _frame(st, workflow_id, workflow, body.frame, body.win, body.step_id)
    ocr = getattr(st.app.runner, "ocr", None)
    if ocr is None:
        raise HTTPException(503, "没有配置文字识别")
    try:
        blocks = read_region(img, scale, (body.x, body.y, body.w, body.h), ocr.read, skip=volatile,
                             read_line=getattr(ocr, "read_line", None))
    except OcrUnavailable as e:
        raise HTTPException(503, str(e)) from e
    return {"win": win or MAIN, "blocks": [b.__dict__ for b in blocks]}


class ReadSuggest(BaseModel):
    frame: str = "latest"
    win: str | None = None


TITLE_BAR = 28  # 标题栏大概这么高（点）：默认框的时候不要


@router.post("/workflows/{workflow_id:path}/read-suggest")
def read_suggest(workflow_id: str, body: ReadSuggest, request: Request):
    """默认框哪一块：画面里最宽、又有字的那一栏（聊天区），上下贴着字。读不到字给 null，界面自己框中间一大块。"""
    st = studio(request)
    workflow = Workflow.load(st.workflow_path(workflow_id))
    img, scale, _ = _frame(st, workflow_id, workflow, body.frame, body.win)
    ocr = getattr(st.app.runner, "ocr", None)
    if ocr is None:
        return {"region": None}
    try:
        r = suggest_region(img, scale, ocr.read, top=TITLE_BAR)
    except OcrUnavailable:
        return {"region": None}
    return {"region": r and dict(zip(("x", "y", "w", "h"), r, strict=True))}


@router.delete("/workflows/{workflow_id:path}/anchors/{page}/{index}")
def delete_anchor(workflow_id: str, page: str, index: int, request: Request):
    st = studio(request)
    try:
        remove_anchor(st.workflow_path(workflow_id), page, index)
    except (KeyError, IndexError, ValueError) as e:
        raise HTTPException(404, "这个锚点已经不在了：刷新一下页面") from e
    return st.describe(workflow_id)
