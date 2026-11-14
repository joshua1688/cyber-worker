"""应用能做的事 = 它的流程：列出操作（带变量说明）、按操作名和变量执行。"""

import random

import pytest
from fakes import FakeActivity, FakeIO, MemoryAudit
from helpers import screen_with

from cyber_worker.adapters.loader import load_packs
from cyber_worker.adapters.screen_adapter import ScreenAdapter
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig
from cyber_worker.engine.ports.platform import Operation
from cyber_worker.flow.executor import Executor
from cyber_worker.flow.runner import Runner, RunResult, RunStatus
from cyber_worker.flow.schema import Click, Flow, Wait, Window
from cyber_worker.flow.screenshot.storage import ScreenshotStorage


def make_flow(platform_dir, stem, name=None, variables=(), notes=None, sends=False, description=""):
    path = platform_dir / "flows" / f"{stem}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    steps = [Click(id="s01", x=1, y=1, sends=True)] if sends else [Wait(id="d01", seconds=0.1)]
    Flow(name=name or stem, description=description, window=Window(app="QQ", width=400, height=300),
         variables=list(variables), variable_notes=notes or {}, steps=steps).dump(path)
    return path


class FakeRun:
    def __init__(self, status=RunStatus.OK):
        self.calls, self.status = [], status

    def __call__(self, flow, variables, dry_run):
        self.calls.append((flow.name, variables, dry_run))
        return RunResult("r1", self.status, 1)


@pytest.fixture
def qq(tmp_path):
    d = tmp_path / "qq"
    make_flow(d, "send", "群里发消息", ["群名", "消息内容"], {"消息内容": "一两句话，口语"}, sends=True,
              description="在群里发一条消息")
    make_flow(d, "read", "读群消息", ["群名"])
    (d / "flows" / "send.pages.yaml").write_text("pages: {}\n", encoding="utf-8")  # 不是流程
    return load_packs(tmp_path, tmp_path / "none")["qq"]


def test_operations_are_the_flows(qq):
    ops = {op.name: op for op in ScreenAdapter(qq, FakeRun()).operations()}
    assert ops == {
        "群里发消息": Operation("群里发消息", "在群里发一条消息", {"群名": "", "消息内容": "一两句话，口语"}, True),
        "读群消息": Operation("读群消息", "", {"群名": ""}, False),
    }


def test_do_runs_the_flow_with_inputs(qq):
    run = FakeRun(RunStatus.DRY_RUN_STOPPED)
    r = ScreenAdapter(qq, run).do("群里发消息", {"群名": "徒步群", "消息内容": "明早见"}, dry_run=True)
    assert run.calls == [("群里发消息", {"群名": "徒步群", "消息内容": "明早见"}, True)]
    assert r.ok and r.status == "dry_run_stopped" and r.run_id == "r1"


def test_unknown_operation_or_input(qq):
    run = FakeRun()
    port = ScreenAdapter(qq, run)
    r = port.do("刷视频")
    assert not r.ok and r.status == "unknown" and "没有「刷视频」这个流程" in r.reason
    r = port.do("读群消息", {"好友": "x"})
    assert r.status == "failed" and "没有变量「好友」" in r.reason and "「群名」" in r.reason
    assert run.calls == []


def test_failed_run_is_not_ok(qq):
    assert not ScreenAdapter(qq, FakeRun(RunStatus.ABORTED)).do("读群消息", {"群名": "x"}).ok


def test_user_flows_cover_builtin_ones(tmp_path):
    user, builtin = tmp_path / "user", tmp_path / "builtin"
    make_flow(builtin / "wechat", "moments", "刷朋友圈（内置）")
    make_flow(user / "wechat", "moments", "刷朋友圈（我改过的）")
    make_flow(builtin / "wechat", "like", "点赞")
    (builtin / "__pycache__").mkdir()
    (user / "notes").mkdir()  # 没有 flows/ 的目录不算应用
    packs = load_packs(user, builtin)
    assert list(packs) == ["wechat"]
    names = {op.name for op in ScreenAdapter(packs["wechat"], FakeRun()).operations()}
    assert names == {"刷朋友圈（我改过的）", "点赞"}


def test_app_runs_operations_through_the_executor(tmp_path):
    """App.platform：和 studio 的「执行」一样进执行器排队，用真的 runner 跑，审计记着是哪个应用。"""
    data = tmp_path / "user_data"
    make_flow(data / "platforms" / "douyin", "scroll", "刷视频")
    io, audit = FakeIO(lambda: screen_with(None)), MemoryAudit()
    storage = ScreenshotStorage(data / "screenshots")
    executor = Executor(FakeActivity(), poll_interval=0.01, resume_after_idle_sec=0)
    app = App(config=Config(paths=PathsConfig(user_data=data)), io=io, activity=executor.activity, storage=storage,
              audit=audit, runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None),
              executor=executor, listen=lambda b, s: None, wait_click=lambda t: None)
    try:
        assert "douyin" in app.platforms() and "github" in app.platforms()  # 你的，加上项目自带的
        r = app.platform("douyin").do("刷视频")
        assert r.ok and r.status == "ok"
        assert {e.platform for e in audit.entries} == {"douyin"} and audit.entries[0].flow == "刷视频"
        with pytest.raises(KeyError, match="没有应用「qq」"):
            app.platform("qq")
    finally:
        executor.shutdown()
