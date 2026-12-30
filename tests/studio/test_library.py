"""助手的工作流库：存下来的就是普通工作流（固定步骤 + 变量），回放真的跑这些步骤。"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import numpy as np
import pytest
from fakes import FakeHotkeys, FakeIO
from fastapi.testclient import TestClient

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.live import WORKFLOW_NAME, BackgroundIO, LiveError, Recorded
from cyber_worker.automation.runner import Gate, Runner
from cyber_worker.automation.schema import Click, TypeText
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.library import StudioLibrary
from cyber_worker.studio.server import create_app


class _Idle:
    def idle_seconds(self):
        return 999.0

    def start(self):
        pass

    def stop(self):
        pass


def _board():
    """一张假计算器：几个不一样的键，按图找能分清。"""
    rng = np.random.default_rng(0)
    img = np.full((400, 400, 3), 40, np.uint8)
    boxes = {}
    for i, key in enumerate(("AC", "=", "7")):
        x, y = 10 + i * 100, 100
        img[y:y + 56, x:x + 56] = rng.integers(0, 255, (56, 56, 3), np.uint8)
        boxes[key] = (float(x), float(y), 56.0, 56.0)
    return img, boxes


class _Target:
    def __init__(self, img):
        self.img = img
        self.done = []

    def geometry(self):
        return WindowGeometry(1000.0, 100.0, 400.0, 400.0, scale=1.0, handle=1)

    def capture(self):
        return self.img

    def press_at(self, x, y):
        self.done.append((x, y))

    def type_char(self, ch):
        self.done.append(ch)


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "user_data"
    io = FakeIO()
    audit = SqliteAuditStore(connect(data / "state.db"))
    storage = ScreenshotStorage(data / "screenshots")
    executor = Executor(_Idle(), poll_interval=0.01)
    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")
    app = App(config=Config.load(cfg).model_copy(update={"paths": PathsConfig(user_data=data)}), io=io,
              activity=executor.activity, storage=storage, audit=audit,
              runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None),
              executor=executor, listen=lambda b, s: s.wait(), wait_click=lambda t: None,
              hotkeys=HotkeyManager(FakeHotkeys()), config_path=cfg)
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        st = c.app.state.studio
        yield c, st, StudioLibrary(st)
    executor.shutdown()


def _crop(img, b):
    return img[int(b[1]):int(b[1] + b[3]), int(b[0]):int(b[0] + b[2])].copy()


def _save(lib, img, boxes):
    steps = [Recorded("按 AC", img, boxes["AC"], _crop(img, boxes["AC"])),
             Recorded("输入 {算式}", img, text="{算式}"),
             Recorded("按 =", img, boxes["="], _crop(img, boxes["="]))]
    geo = WindowGeometry(1000.0, 100.0, 400.0, 400.0, scale=1.0, handle=1)
    return lib.save_built(WORKFLOW_NAME, "Calculator", geo, img, boxes["7"], steps)


def test_built_workflow_is_fixed_steps_plus_a_variable(env):
    c, st, lib = env
    img, boxes = _board()
    assert lib.find(WORKFLOW_NAME) is None
    fid = _save(lib, img, boxes)
    assert lib.find(WORKFLOW_NAME) == fid
    workflow = st.load(fid)
    assert workflow.variables == ["算式"]
    assert isinstance(workflow.steps[0], Click) and workflow.steps[0].finds_target
    typed = workflow.steps[1]
    assert isinstance(typed, TypeText) and typed.text == "{算式}" and not typed.clear_first and typed.expected_page
    assert all(s.shot for s in workflow.steps)
    assert lib.labels(fid) == ["按 AC", "输入 {算式}", "按 ="]
    d = c.get(f"/api/workflows/{fid}/detail")
    assert d.status_code == 200 and d.json()["workflow"]["steps"][1]["text"] == "{算式}"  # 编辑器看到的就是它


def test_replay_runs_the_saved_steps_with_the_variable_filled(env):
    _, st, lib = env
    img, boxes = _board()
    fid = _save(lib, img, boxes)
    before = st.workflow_path(fid).read_text(encoding="utf-8")
    t = _Target(img)
    io = BackgroundIO(t, lambda x, y: None, lambda: None, sleep=lambda s: None)
    status, reason = lib.replay(fid, {"算式": "12×8"}, io, Gate())
    assert status == "ok", reason
    ac, eq = boxes["AC"], boxes["="]
    assert t.done[1:-1] == list("12×8")  # 没有手误，也不多按
    x, y = t.done[0]
    assert 1000 + ac[0] <= x <= 1000 + ac[0] + ac[2] and 100 + ac[1] <= y <= 100 + ac[1] + ac[3]
    x, y = t.done[-1]
    assert 1000 + eq[0] <= x <= 1000 + eq[0] + eq[2] and 100 + eq[1] <= y <= 100 + eq[1] + eq[3]
    assert st.workflow_path(fid).read_text(encoding="utf-8") == before


def test_editing_a_saved_step_changes_what_replay_does(env):
    _, st, lib = env
    img, boxes = _board()
    fid = _save(lib, img, boxes)
    workflow = st.load(fid)
    workflow.steps = [s for s in workflow.steps if s.id != "s03"]  # 用户在编辑器里删掉「按 =」
    workflow.dump(st.workflow_path(fid))
    t = _Target(img)
    io = BackgroundIO(t, lambda x, y: None, lambda: None, sleep=lambda s: None)
    status, reason = lib.replay(fid, {"算式": "1+1"}, io, Gate())
    assert status == "ok", reason
    assert t.done[1:] == list("1+1")  # 少按了最后一下，说明回放真的读步骤


def test_old_workflow_without_variable_says_how_to_fix(env):
    _, st, lib = env
    img, boxes = _board()
    fid = _save(lib, img, boxes)
    workflow = st.load(fid)
    workflow.variables, workflow.backstage = [], False  # 以前建的工作流没有这个标记
    workflow.dump(st.workflow_path(fid))
    with pytest.raises(LiveError, match="旧版本"):
        lib.labels(fid)


def test_old_workflow_is_skipped_and_a_new_one_is_built_next_to_it(env):
    """之前版本建的工作流没有变量：助手跳过它重新建，不让用户去删，旧工作流原样留着。"""
    _, st, lib = env
    img, boxes = _board()
    old = _save(lib, img, boxes)
    workflow = st.load(old)
    workflow.variables, workflow.backstage = [], False
    workflow.dump(st.workflow_path(old))
    assert lib.find(WORKFLOW_NAME) is None

    new = _save(lib, img, boxes)
    assert new != old
    assert st.load(new).name == f"{WORKFLOW_NAME}-2"
    assert lib.find(WORKFLOW_NAME) == new  # 下次直接复用新的，不会一直新建
    assert st.load(old).variables == []


def test_workflow_built_by_the_assistant_shows_up_with_its_steps(env):
    """用户在应用页能看到：新应用、这个工作流、每一步。"""
    c, st, lib = env
    img, boxes = _board()
    steps = [Recorded("点「清除」", img, boxes["AC"], _crop(img, boxes["AC"])),
             Recorded("输入 {内容}", img, text="{内容}"), Recorded("按 Enter", img, key="enter")]
    geo = WindowGeometry(1000.0, 100.0, 400.0, 400.0, scale=1.0, handle=1)
    fid = lib.save_built("记事本写字", "记事本", geo, img, (0.0, 0.0, 400.0, 28.0), steps,
                         variables=("内容",), description="在记事本里写一句话")
    workflow = st.load(fid)
    assert workflow.backstage and workflow.variables == ["内容"] and workflow.description == "在记事本里写一句话"
    assert [s.note for s in workflow.steps] == ["点「清除」", "输入 {内容}", "按 Enter"]
    assert workflow.steps[2].combo == "enter"
    assert lib.backstage("记事本写字") == (fid, "记事本")
    apps = c.get("/api/apps").json()
    shown = str(apps)
    assert "记事本写字" in shown and "记事本" in shown
    assert [o.name for o in lib.operations()] == ["记事本写字"]


def test_workflow_the_assistant_built_can_be_replayed_whatever_its_variables(env):
    """回归：它存的工作流变量不叫「算式」，第二次回放曾被当成旧版本。页面名也不能写死成计算器。"""
    _, st, lib = env
    img, _boxes = _board()
    steps = [Recorded("输入 {内容}", img, text="{内容}")]
    geo = WindowGeometry(1000.0, 100.0, 400.0, 400.0, scale=1.0, handle=1)
    fid = lib.save_built("写字", "文本编辑", geo, img, (0.0, 0.0, 400.0, 28.0), steps, variables=("内容",), description="写")
    assert lib.labels(fid) == ["输入 {内容}"]
    assert st.load(fid).steps[0].expected_page == "文本编辑"


def test_input_box_click_is_saved_by_position(env):
    _, st, lib = env
    img, _boxes = _board()
    steps = [Recorded("点「输入框」", img, (10.0, 20.0, 100.0, 40.0)), Recorded("输入 {内容}", img, text="{内容}")]
    geo = WindowGeometry(1000.0, 100.0, 400.0, 400.0, scale=1.0, handle=1)
    fid = lib.save_built("写", "文本编辑", geo, img, (0.0, 0.0, 400.0, 28.0), steps, variables=("内容",), description="写")
    click = st.load(fid).steps[0]
    assert click.locate == "coord" and (click.x, click.y) == (60.0, 40.0)


def test_every_step_kind_is_saved_as_a_normal_step(env):
    _, st, lib = env
    img, _boxes = _board()

    def g(label, **k):
        return Recorded(label, img, gesture={"at": (10.0, 20.0), "to": None, "size": (400.0, 400.0), **k})

    click = {"kind": "click", "button": "left", "count": 1, "hold": 0.0, "modifiers": []}
    steps = [g("双击", **{**click, "count": 2}), g("右键", **{**click, "button": "right"}), g("长按", **{**click, "hold": 2.0}),
             g("按住点", **{**click, "modifiers": ["cmd"]}), g("悬停", kind="hover"),
             Recorded("拖", img, gesture={"kind": "drag", "at": (1.0, 2.0), "to": (3.0, 4.0)}),
             g("滚", kind="scroll", direction="down", amount=3), Recorded("按", img, key="cmd+a"),
             Recorded("等", img, gesture={"kind": "wait", "seconds": 1.0}), g("读", kind="read")]
    geo = WindowGeometry(1000.0, 100.0, 400.0, 400.0, scale=1.0, handle=1)
    fid = lib.save_built("手势", "程序", geo, img, (0.0, 0.0, 400.0, 28.0), steps, variables=(), description="d")
    workflow = st.load(fid)
    actions = [s.action for s in workflow.steps if s.action != "wait"]
    assert actions == ["click", "click", "click", "click", "hover", "drag", "scroll", "key", "read"]
    by_note = {s.note: s for s in workflow.steps}
    assert by_note["双击"].count == 2 and by_note["右键"].button == "right" and by_note["长按"].hold == 2.0
    assert by_note["按住点"].modifiers == ["cmd"] and by_note["滚"].dy == 3 and by_note["按"].combo == "cmd+a"
    assert by_note["等"].seconds == 1.0 and by_note["读"].w == 400.0


def test_a_failing_workflow_rests_for_a_day_and_can_still_be_named(env):
    """连着失败两次先停用：别的话里不给模型；点了它的名照样能用；停用满一天再给一次机会；做成一次就恢复。"""
    _, st, lib = env
    img, boxes = _board()
    workflow_id = _save(lib, img, boxes)
    name = st.load(workflow_id).name
    offered = lambda said="算个数": [o.name for o in lib.operations(said)]  # noqa: E731
    lib.note_replay(workflow_id, False)
    assert offered() == [name]
    lib.note_replay(workflow_id, False)
    assert offered() == [] and offered(f"用「{name}」算一下") == [name]

    workflow = st.load(workflow_id)
    workflow.missed_at = (datetime.now() - timedelta(days=1, minutes=1)).isoformat()
    workflow.dump(st.workflow_path(workflow_id))
    assert offered() == [name]
    lib.note_replay(workflow_id, True)
    assert st.load(workflow_id).misses == 0 and st.load(workflow_id).missed_at is None
