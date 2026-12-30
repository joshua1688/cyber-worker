"""助手能用话做界面上的事：清空聊天记录等交差以后、撤销最近一处、按名字找、设置和编辑器里的改动都先核对。"""
import time
from types import SimpleNamespace

import pytest
from live_fakes import D, agent_runner, wait_end

from cyber_worker.automation.schema import Workflow
from cyber_worker.engine.planner.tools import APP_QUERIES
from cyber_worker.studio import actions, commands


class Hub:
    def __init__(self):
        self.sent = []

    def publish(self, e):
        self.sent.append(e)


def registry(**st):
    st = SimpleNamespace(hub=Hub(), **st)
    reg = actions.Registry(st, persona=None)
    st.actions = reg
    return reg


def test_every_state_can_be_asked_by_the_assistant():
    commands.load()
    assert set(commands.STATES) == set(APP_QUERIES)


def test_no_agent_command_needs_an_id_it_cannot_look_up():
    commands.load()
    for spec in commands.CATALOG.values():
        if not spec.agent:
            continue
        for name in spec.params.get("required") or []:
            about = str(spec.params["properties"][name].get("description") or "")
            assert "页面上用" not in about, f"{spec.id} 必须写 {name}，助手却查不到它"


def test_clearing_waits_until_the_answer_is_kept_and_can_be_undone():
    r, _, _, asked = agent_runner([D("app_do", action="chat.clear", args={}, answer="好，清了")])
    reg = registry(live=r)
    r.actions = reg
    r._keep({"kind": "reach", "text": "早"}, at=1.0)
    r.start("清空聊天记录")
    wait_end(r)
    deadline = time.monotonic() + 5
    while r.transcript() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(asked) == 1 and r.state()["status"] == "done"  # 清完就算做完，不再问一次
    assert r.transcript() == [] and r._history == []
    assert {"type": "chat_cleared"} in reg.st.hub.sent
    assert reg.latest() == ("chat", "清空聊天记录")
    assert reg.undo("chat")
    assert [e["kind"] for e in r.transcript()] == ["reach", "run"]


def test_clearing_is_refused_while_other_work_runs():
    live = SimpleNamespace(others_busy=lambda: True)
    with pytest.raises(ValueError, match="等做完再清"):
        registry(live=live).run("chat.clear", {})


def test_undo_without_an_id_takes_back_the_latest_change_and_says_which():
    undone = []
    reg = registry(live=SimpleNamespace(mark_card=lambda *a, **k: None))
    reg.remember("a", "音效", lambda: undone.append("a"))
    reg.remember("b", "主题", lambda: undone.append("b"))
    assert reg.run("action.undo", {})["say"] == "撤销了：主题"
    assert reg.run("action.undo", {})["say"] == "撤销了：音效"
    assert undone == ["b", "a"]
    with pytest.raises(ValueError, match="没有能撤销的"):
        reg.run("action.undo", {})


def test_merged_changes_are_undone_together():
    undone = []
    reg = registry()
    for k in ("a", "b"):
        reg.remember(k, k, lambda k=k: undone.append(k))
    reg.merge("a", "b")
    assert reg.latest() == ("a", "a；b") and reg.undo("a") and undone == ["b", "a"]


def test_downloaded_files_are_found_by_name():
    from cyber_worker.studio.commands.assistant import _file
    rows = [{"id": "2", "name": "报告.pdf", "status": "done"}, {"id": "1", "name": "发票.pdf", "status": "going"}]
    ctx = SimpleNamespace(st=SimpleNamespace(live=SimpleNamespace(file_rows=lambda: rows)))
    assert _file(ctx, {}, "done") == "2"
    assert _file(ctx, {"name": "发票"}, "going") == "1"
    with pytest.raises(ValueError, match="没有对得上的"):
        _file(ctx, {"name": "发票"}, "done")


@pytest.mark.parametrize(("text", "want"), [("9-12,14-16", [9, 10, 11, 14, 15]), ("22-2", [0, 1, 22, 23])])
def test_online_hours_are_read_from_spans(text, want):
    from cyber_worker.studio.commands.persona import _hours
    assert _hours(text) == want


def test_online_hours_reject_what_is_not_a_span():
    from cyber_worker.studio.commands.persona import _hours
    with pytest.raises(ValueError):
        _hours("晚上")


def _editor(tmp_path):
    path = tmp_path / "f.yaml"
    Workflow.model_validate({"name": "发消息", "window": {"app": "QQ", "width": 800, "height": 600}, "steps": [
        {"id": "d01", "action": "wait", "seconds": 1},
        {"id": "s01", "action": "key", "combo": "enter"}]}).dump(path)
    reg = registry(current_id="qq/workflows/f.yaml", workflow_path=lambda fid: path)
    sent = []
    reg.page = lambda cid, args: sent.append((cid, args)) or ""
    return reg, sent


def test_editor_changes_are_checked_before_the_page_gets_them(tmp_path):
    reg, sent = _editor(tmp_path)
    assert "s01（按键）" in reg.query("editor")
    reg.run("editor.set", {"step": "1", "fields": {"combo": "ctrl+v"}})
    reg.run("editor.set", {"step": "d01", "fields": {"seconds": 3}})
    assert sent == [("editor.set", {"step": "s01", "fields": {"combo": "ctrl+v"}}),
                    ("editor.set", {"step": "d01", "fields": {"seconds": 3}})]
    for bad in ({"step": "1", "fields": {"nope": 1}}, {"step": "d01", "fields": {"seconds": "很久"}},
                {"step": "9", "fields": {"combo": "a"}}, {"step": "1", "fields": {"action": "click"}}, {"fields": {"name": "x"}}):
        with pytest.raises(ValueError):
            reg.run("editor.set", bad)
    assert len(sent) == 2


def test_settings_open_at_a_section():
    reg, sent = registry(), []
    reg.page = lambda cid, args: sent.append((cid, args)) or ""
    assert "推送" in reg.run("page.open", {"page": "settings", "section": "push"})["say"]
    assert sent == [("page.open", {"page": "settings", "section": "push"})]


def test_same_named_recordings_are_told_apart_by_time():
    from cyber_worker.studio.commands.recording import _known
    rows = [{"id": "a-9", "title": "刷抖音", "at": "2026-12-15T23:03:52"},
            {"id": "a", "title": "刷抖音", "at": "2026-12-15T21:30:00"},
            {"id": "b", "title": "算数", "at": "2026-12-15T21:30:00"}]
    assert _known(rows, "a-9", "录像") == "a-9" and _known(rows, "算数", "录像") == "b"
    assert _known(rows, "刷抖音 12-15 23:03", "录像") == "a-9" and _known(rows, "刷抖音（21:30）", "录像") == "a"
    with pytest.raises(ValueError, match="加上时间"):
        _known(rows, "刷抖音", "录像")
    with pytest.raises(ValueError, match="没有这个"):
        _known(rows, "海贼王", "录像")


def test_names_are_turned_into_ids_for_the_settings_api():
    from cyber_worker.studio.commands.services import pick
    rows = [{"id": "n2", "name": "家里的机器人"}, {"id": "n3", "name": "飞书"}]
    assert pick(rows, "机器人", "推送") == "n2" and pick(rows, "n3", "推送") == "n3"
    with pytest.raises(ValueError, match="现有：家里的机器人、飞书"):
        pick(rows, "钉钉", "推送")


def test_undo_says_what_it_is_like_now():
    from cyber_worker.studio.actions import _undone
    assert _undone({"label": "操作音效", "before": "开", "after": "关"}) == "操作音效现在是「开」"
    assert _undone({"label": "兴趣", "before": "", "after": "+ 露营"}) == "兴趣里的「露营」去掉了"
    assert _undone({"label": "兴趣", "before": "", "after": "− 露营"}) == "兴趣里的「露营」加回来了"
