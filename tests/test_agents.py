"""派活给别的智能体（ACP）：协议来回、该问的问、改动能算出来也能退回去。"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent.tools import run_agent
from cyber_worker.engine import agent_brief, agent_policy, agent_steps, command_words
from cyber_worker.engine.planner import Rejected, Situation, check
from cyber_worker.engine.ports.agents import AgentInfo, AgentUnavailable, AskOption, FileChange, PermissionAsk, ToolStep
from cyber_worker.infra.agents import catalog
from cyber_worker.infra.agents import hub as hubs
from cyber_worker.infra.agents.changes import ChangeStore, Snapshot, compare
from cyber_worker.infra.agents.edits import change_of
from cyber_worker.infra.agents.session import Turn

FAKE = Path(__file__).with_name("fake_acp_agent.py")
YES_NO = (AskOption("yes", "Yes", "allow_once"), AskOption("no", "No", "reject_once"))


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "shop"
    folder.mkdir()
    (folder / "cart.py").write_text("price = 10\n", encoding="utf-8")
    (folder / "old.py").write_text("x = 1\n", encoding="utf-8")
    return folder


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "CATALOG", (catalog.Entry("fake", "fake", "Fake Code", "claude", careful="careful"),))
    monkeypatch.setenv("CLAUDECODE", "1")
    h = hubs.AgentHub(tmp_path / "agents", tmp_path / "node")
    h.data["agents"]["fake"] = {"cmd": [sys.executable, str(FAKE)], "login": False}
    yield h
    h.close()


class Runner(run_agent.AgentTools):
    """只有 run_agent 用得到的那几样。"""

    def __init__(self, hub, answers=()):
        import threading
        self.agents, self.answers, self.asked, self._lock = hub, list(answers), [], threading.RLock()
        self.options = []
        self.unread = lambda run: False

    def _file_named(self, given):
        return given

    def _begin(self, run, name, think, action=""):
        run.names.append(name)

    def _check(self): ...
    def _touch(self): ...

    def _unread(self, run):
        return self.unread(run)

    def _wait_answer(self, run, question, options):
        self.asked.append((question, [o["title"] for o in options]))
        self.options.append(options)
        return self.answers.pop(0) if self.answers else None


def _run():
    return SimpleNamespace(cards=[], names=[], removal_ok=[], turned_down=False, unattended=False, agent_card=None)


def _args(**a):
    return SimpleNamespace(think="", args={"agent": "", "task": "", "folder": "", "fresh": False, "stop": False, **a})


def test_edits_go_ahead_and_deletes_are_asked(hub, project):
    rt, run = Runner(hub, ["删除"]), _run()
    said = rt._run_agent(run, _args(task="改价格", folder=str(project)))
    assert rt.asked == [("Fake Code 要执行这条会删东西的命令，可以吗？\nrm old.py", ["删除", "算了"])]
    assert (project / "cart.py").read_text(encoding="utf-8") == "price = 90\n" and not (project / "old.py").exists()
    [card] = run.cards
    assert card["state"] == "done" and card["folder"] == "shop"
    assert [(f["path"], f["status"], f["note"], f["added"], f["removed"]) for f in card["files"]] == [
        ("cart.py", "edited", "价格改对了", 1, 1), ("old.py", "removed", "删掉了", 0, 1)]
    assert card["files"][0]["lines"] == [["-", "price = 10", 1], ["+", "price = 90", 1]]
    assert "先看看。\n\n好了，环境 None" in said and "改动说明" not in said  # 它自己的账号：不带本软件的环境
    assert hub.recent() == [str(project)]
    json.dumps(card)

    assert hub.store.move(card["change"], back=True) == (2, [])
    assert (project / "cart.py").read_text(encoding="utf-8") == "price = 10\n" and (project / "old.py").exists()
    assert hub.store.undone(card["change"]) is True
    (project / "cart.py").write_text("price = 5\n", encoding="utf-8")  # 用户后来自己改过的不盖掉
    assert hub.store.move(card["change"], back=False) == (1, ["cart.py"])
    assert (project / "cart.py").read_text(encoding="utf-8") == "price = 5\n"


@pytest.mark.parametrize(("answers", "unattended"), [(["算了"], False), ([], False), (["删除"], True)])
def test_nothing_is_deleted_without_a_yes(hub, project, answers, unattended):
    rt, run = Runner(hub, answers), _run()
    run.unattended = unattended
    said = rt._run_agent(run, _args(task="改价格", folder=str(project)))
    assert (project / "old.py").exists() and ("没同意" in said or "用户回答：算了" in said)
    assert len(rt.asked) == (0 if unattended else 1)
    assert [r["state"] for r in run.cards[0]["steps"]] == ["done", "failed"]


def test_ask_everything_and_allow_the_rest(hub, project):
    hub.set("fake", ask="all")
    rt = Runner(hub, ["这件事里都可以", "删除"])
    rt._run_agent(_run(), _args(task="改价格", folder=str(project)))
    assert [q.split("\n")[0] for q, _ in rt.asked] == [
        "Fake Code 要改 cart.py，可以吗？", "Fake Code 要执行这条会删东西的命令，可以吗？"]


def test_the_user_can_cut_in_and_stop_it(hub, project):
    rt, run = Runner(hub), _run()
    rt.unread = lambda run: True
    assert rt._run_agent(run, _args(task="等着", folder=str(project))) == run_agent.LEFT
    turn = hub.current("fake")
    assert not turn.done()
    with pytest.raises(AgentUnavailable, match="没干完"):
        hub.start("fake", project, "别的")
    assert "停下" in rt._run_agent(run, _args(stop=True))
    rt._settle(turn)
    assert turn.done() and turn.stopped and run.cards[0]["state"] == "stopped"


def test_an_unfinished_job_stops_with_the_task(hub, project):
    rt, run = Runner(hub), _run()
    rt.unread = lambda run: True
    rt._run_agent(run, _args(task="等着", folder=str(project)))
    run_agent.leave(hub, run)
    rt._settle(hub.current("fake"))
    assert hub.current("fake").stopped


def test_follow_up_keeps_the_folder(hub, project):
    rt, run = Runner(hub, ["算了", "算了"]), _run()
    rt._run_agent(run, _args(task="改价格", folder=str(project)))
    first = hub._sessions["fake"]
    rt._run_agent(run, _args(task="再改改"))
    assert hub._sessions["fake"] is first and len(run.cards) == 2


def test_signed_out_and_missing_agents_say_what_to_do(hub, project):
    hub.data["agents"]["fake"]["cmd"].append("--signed-out")
    with pytest.raises(AgentUnavailable, match="登录"):
        hub.start("fake", project, "x")
    assert hub.ready() == [] and hub.status()[0]["state"] == "login"
    hub.data["agents"]["fake"].pop("cmd")
    with pytest.raises(AgentUnavailable, match="安装"):
        hub.start("fake", project, "x")


def test_an_agent_that_cannot_ask_first_is_not_used(hub, project, monkeypatch):
    monkeypatch.setattr(catalog, "CATALOG", (catalog.Entry("fake", "fake", "Fake Code", "claude", careful="gone"),))
    with pytest.raises(AgentUnavailable, match="先问"):
        hub.start("fake", project, "x")


def test_paths_are_absolute_and_a_failed_check_is_not_ready(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(catalog, "CATALOG", (catalog.Entry("fake", "fake", "Fake Code", "claude"),))
    h = hubs.AgentHub(Path("data"), Path("node"))
    assert h.root.is_absolute() and h.node_root.is_absolute()
    h.data["agents"]["fake"] = {"cmd": ["x"]}  # 装了，还没试过能不能用
    assert h.ready() == [] and h.status()[0]["state"] == "no"


def test_install_checks_and_learns_the_models(hub, monkeypatch):
    hub.data["agents"].clear()
    got = {"cmd": [sys.executable, str(FAKE)], "env": {}, "version": "1"}
    monkeypatch.setattr(catalog, "install", lambda entry, home, node_root: got)
    hub.install("fake")
    end = time.monotonic() + 10
    while hub._busy and time.monotonic() < end:
        time.sleep(0.02)
    [row] = hub.status()
    assert row["state"] == "ok" and row["default"] and [m["name"] for m in row["models"]] == ["Big", "Small"]
    assert hub.set("fake", model="small") == {"model": ""}
    with pytest.raises(ValueError):
        hub.set("fake", model="nope")


def _ask(kind="execute", command="", paths=(), options=YES_NO, emptied=()):
    return PermissionAsk(ToolStep("1", kind, command=command, paths=paths, emptied=emptied), options)


@pytest.mark.parametrize(("ask", "policy", "want"), [
    (_ask(command="python3 -m pytest"), "none", ""), (_ask(command="python3 -m pytest"), "commands", "command"),
    (_ask("edit", paths=("a.py",)), "commands", ""), (_ask("edit", paths=("a.py",)), "all", "change"),
    (_ask("read", paths=("/etc/hosts",)), "all", ""),
    (_ask(command="cat > t.py <<'E'\nx\nE\npython3 t.py && rm old.py"), "none", "remove"),
    (_ask(command="python3 -c \"from pathlib import Path; Path('a').unlink()\""), "none", "remove"),
    (_ask("delete", paths=("a.py",)), "none", "remove"), (_ask("edit", paths=("a.py",), emptied=("a.py",)), "none", "remove"),
    (_ask("edit", paths=("/Users/x/other/a.py",)), "none", "outside"), (_ask("edit", paths=("../b/a.py",)), "none", "outside"),
    (_ask(command="echo hi > ~/notes.txt"), "none", "outside"), (_ask(command="cp ~/a.png ./a.png"), "none", ""),
    (_ask(command="cp a.png ~/b.png"), "none", "outside"), (_ask(command="sudo make install"), "none", "outside"),
    (_ask(command="ls 2>/dev/null 2>&1"), "none", ""), (_ask(command="echo x > /tmp/log"), "none", ""),
    (_ask(command="/bin/zsh -lc 'touch ~/x'"), "none", "outside"),
    (_ask("switch_mode", options=(AskOption("a", "Plan A", "allow_once"),)), "none", "choose")])
def test_when_to_ask(ask, policy, want):
    assert agent_policy.why_ask(ask, policy, Path("/Users/x/proj")) == want


def test_changes_skip_dependencies_and_binary(tmp_path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "a.txt").write_text("1\n--- 2\n", encoding="utf-8")
    before = Snapshot(tmp_path)
    (tmp_path / "node_modules" / "x.js").write_text("x", encoding="utf-8")
    (tmp_path / "pic.png").write_bytes(b"\0\1")
    (tmp_path / "a.txt").write_text("1\n", encoding="utf-8")
    got = compare(before, after := Snapshot(tmp_path))
    assert got == [FileChange("a.txt", "edited", 0, 1, [(" ", "1", 1), ("-", "--- 2", 2)]), FileChange("pic.png", "new")]
    store = ChangeStore(tmp_path / "changes")
    key = store.save(before, after, got)
    assert store.move(key, back=True) == (2, []) and not (tmp_path / "pic.png").exists()
    assert store.undone("nope") is None
    with pytest.raises(ValueError):
        store.move("../x", back=True)


def test_notes_are_read_off_the_answer():
    said, notes = agent_brief.split("改好了。\n\n**【改动说明】**\n- `/p/shop/cart.py`：折扣公式改对了\ntest_cart.py: 加了测试")
    assert said == "改好了。"
    assert agent_brief.note_for("cart.py", notes) == "折扣公式改对了"
    assert agent_brief.note_for("test_cart.py", notes) == "加了测试"
    assert agent_brief.note_for("art.py", notes) == ""
    assert agent_brief.split("没改") == ("没改", {})


def test_only_a_refused_step_is_crossed_out():
    assert run_agent.shown_state(ToolStep("1", state="failed")) == "skip"
    assert run_agent.shown_state(ToolStep("1", state="failed", refused=True)) == "failed"


def test_step_words_are_plain():
    wrapped = "/bin/zsh -lc 'python3 -m pytest'"
    assert agent_steps.words(ToolStep("1", "execute", command=wrapped)) == "跑测试"
    assert agent_steps.words(ToolStep("1", "execute", note="跑测试", command="x")) == "跑测试"
    assert agent_steps.words(ToolStep("1", "edit", "Editing files", paths=("/a/cart.py",))) == "改 cart.py"
    assert agent_steps.words(ToolStep("1", "read", "List files")) == "看文件"


@pytest.mark.parametrize(("command", "want"), [
    ("cat cart.py && cat old.py", "看 cart.py、old.py"), ("ls -la", "看文件"), ("cd shop && npm run test", "跑测试"),
    ("sed -n '1,120p' src/cart.py", "看 cart.py"), ("sed -i '' 's/a/b/' cart.py", "改 cart.py"),
    ("python3 -c 'from cart import total; print(total([1], 2))'", "运行一段脚本"),
    ("python3 tools/make.py --all", "运行 make.py"),
    ("cat cart.py && rm cart.py", "删文件"), ("npm install lodash", "装依赖"), ("git status --short", "看文件"),
    ("git commit -m 'x y'", "运行 git commit"), ("make build", "运行 make build"),
    ("uv run ruff check src", "检查代码"), ("npx vite", "运行 vite"),
    ("cd a && uv run cyber-worker stats", "运行 cyber-worker stats")])
def test_commands_in_plain_words(command, want):
    assert command_words.plain(command) == want


def test_planner_rules_for_run_agent(tmp_path):
    s = Situation(task="改代码", agents=(AgentInfo("claude", "Claude Code", default=True),))

    def go(**a):
        return check({"think": "派活", "tool": "run_agent", "args": a}, s).args
    assert go(task="改", folder=str(tmp_path))["folder"] == str(tmp_path.resolve())
    assert go(task="改", agent="Claude Code", folder=str(tmp_path))["agent"] == "claude"
    for bad, why in (({"folder": "~"}, "太大"), ({"folder": "/"}, "太大"), ({"folder": "shop"}, "完整路径"),
                     ({"agent": "Codex"}, "没有能用的"), ({"folder": str(tmp_path / "a" / "b")}, "没有「")):
        with pytest.raises(Rejected, match=why):
            go(task="改", **bad)
    with pytest.raises(Rejected, match="安装"):
        check({"think": "派活", "tool": "run_agent", "args": {"task": "x"}}, Situation(task="x"))


def test_install_from_the_registry(tmp_path, monkeypatch):
    entry = catalog.Entry("x", "x-acp", "X", "x")
    how = {"npx": {"package": "@a/x-acp@2", "args": ["--acp"]}}
    listed = json.dumps({"agents": [{"id": "x-acp", "version": "2", "distribution": how}]})
    monkeypatch.setattr(catalog.node, "ensure", lambda root: tmp_path / "bin")

    def npm(cmd, **_):
        home = Path(cmd[cmd.index("--prefix") + 1]) / "node_modules" / "@a" / "x-acp"
        home.mkdir(parents=True)
        (home / "package.json").write_text('{"bin": {"x-acp": "main.js"}}', encoding="utf-8")
        (home / "main.js").write_text("", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")
    got = catalog.install(entry, tmp_path / "x", tmp_path / "node", get=lambda url: listed.encode(), run=npm)
    assert got["version"] == "2" and got["cmd"][1].endswith("main.js") and got["cmd"][2:] == ["--acp"]
    with pytest.raises(LookupError):
        catalog.install(catalog.Entry("y", "y", "Y", "y"), tmp_path / "y", tmp_path, get=lambda url: listed.encode())


def _tool(turn, sid="t1", **u):
    turn.update({"sessionUpdate": "tool_call_update", "toolCallId": sid, **u})


def _say(turn, text):
    turn.update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})


def test_the_terminal_shows_what_it_sent_in_order_and_live():
    """Codex 的样子：输出一行行来，跑完又整段给一遍（不能放两遍）；改的行等真改成了才放。"""
    turn = Turn(None, None, None)
    _say(turn, "先跑")
    _say(turn, "一遍。")
    _tool(turn, kind="execute", status="in_progress", rawInput={"command": "/bin/zsh -lc 'pytest -q'"})
    _tool(turn, _meta={"terminal_output_delta": {"data": "\x1b[32m1 passed\x1b[0m\n"}})
    seen = turn.terminal.since(0)
    assert [(b["k"], b["text"], b["out"], b["state"]) for b in seen["blocks"]] == [
        ("say", "先跑一遍。", "", ""), ("cmd", "pytest -q", "1 passed\n", "run")]
    _tool(turn, _meta={"terminal_output_delta": {"data": "10%\r100%\n"}})
    _tool(turn, _meta={"terminal_output_delta": {"data": "\n\n"}})
    _tool(turn, status="completed", content=[{"type": "content", "content": {"type": "text", "text": "1 passed\n10%\r100%\n"}}])
    [cmd] = turn.terminal.since(seen["v"])["blocks"]  # 只给变过的
    assert cmd["out"] == "1 passed\n100%\n" and cmd["state"] == "done"
    diff = [{"type": "diff", "path": "/p/cart.py", "oldText": "a - b\n", "newText": "a * b\n"}]
    _tool(turn, "t2", kind="edit", status="in_progress", locations=[{"path": "/p/cart.py"}], content=diff)
    assert turn.terminal.since(0)["blocks"][-1]["lines"] == []
    _tool(turn, "t2", status="completed")
    last = turn.terminal.since(0)["blocks"][-1]
    assert (last["text"], last["lines"]) == ("改 cart.py", [["/p/cart.py", [["-", "a - b", 0], ["+", "a * b", 0]]]])


def test_the_terminal_with_output_given_only_at_the_end():
    """Claude Code 的样子：命令一点点写出来、跑完才给输出；读文件只写读了哪个。"""
    turn = Turn(None, None, None)
    _tool(turn, kind="execute", status="pending", title="Terminal", rawInput={})
    assert turn.terminal.since(0)["blocks"] == []
    _tool(turn, rawInput={"command": "ls x", "description": "看看"}, content=[{"type": "content", "content": {"text": "看看"}}])
    _tool(turn, status="failed", rawOutput="ls: x: No such file")
    _tool(turn, "t2", kind="read", status="completed", locations=[{"path": "/p/a.py"}], rawOutput="1\tx = 1")
    _tool(turn, "t3", kind="execute", rawInput={"command": "sleep 99"})
    turn.finish({"stopReason": "cancelled"}, None)
    got = turn.terminal.since(0)
    assert got["over"] and [(b["text"], b["out"], b["state"]) for b in got["blocks"]] == [
        ("ls x", "ls: x: No such file", "failed"), ("看 a.py", "", "done"), ("sleep 99", "", "stopped")]


def test_a_command_still_running_is_never_hidden():
    turn = Turn(None, None, None)
    _tool(turn, kind="execute", rawInput={"command": "pytest"})
    for n in range(6):
        _tool(turn, f"e{n}", kind="edit", status="completed", locations=[{"path": f"/p/f{n}.py"}])
    rows, more = run_agent.rows_of(turn)
    assert rows[-1] == {"text": "跑测试", "state": "run"} and more == 3
    _tool(turn, status="completed")
    assert run_agent.rows_of(turn)[0][-1] == {"text": run_agent.THINKING, "state": "run"}


def test_files_the_project_ignores_are_not_listed_but_can_be_undone(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("out/\n.env\n", encoding="utf-8")
    (tmp_path / ".env").write_text("A=1", encoding="utf-8")
    before = Snapshot(tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "报告.json").write_text("{}", encoding="utf-8")
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".env").write_text("A=2", encoding="utf-8")
    got = compare(before, after := Snapshot(tmp_path))
    assert {c.path: c.generated for c in got} == {".env": False, "a.py": False, "out/报告.json": True}  # 改了本来就有的照样列出来
    store = ChangeStore(tmp_path.parent / "changes")
    assert store.move(store.save(before, after, got), back=True) == (3, [])


def test_the_page_reads_the_process_by_its_number(hub, project):
    rt, run = Runner(hub, ["算了"]), _run()
    rt._run_agent(run, _args(task="把价格改对，别的别动", folder=str(project)))
    got = hub.terminal(run.cards[0]["term"], 0)
    assert got["over"] and [b["text"] for b in got["blocks"]][:2] == ["先看看。", "改 cart.py"]
    assert next(b["state"] for b in got["blocks"] if b["text"] == "rm old.py") in ("refused", "stopped")
    assert hub.terminal("nope", 0) is None


@pytest.mark.parametrize(("task", "want"), [
    ("在 /Users/x/a-b/demo 里运行 slow.py 等它跑完，再删掉 old.py", "运行 slow.py 等它跑完"),
    ("改好购物车的打折。别动别的", "改好购物车的打折"), ("把 ~/p/shop 目录下的测试修好", "把测试修好"),
    ("把 src/cart.py 里的减法改成乘法", "把 src/cart.py 里的减法改成乘法")])
def test_the_job_in_one_line_without_the_folder(task, want):
    assert run_agent.headline(task) == want


def test_changes_carry_line_numbers_and_a_little_context(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("\n".join(f"第{i}行" for i in range(1, 21)), encoding="utf-8")
    before = Snapshot(tmp_path)
    rows = f.read_text(encoding="utf-8").split("\n")
    rows[9] = "改过"
    rows.append("新加")
    f.write_text("\n".join(rows), encoding="utf-8")
    [c] = compare(before, Snapshot(tmp_path))
    assert (c.added, c.removed) == (2, 1)
    assert c.lines == [(" ", "第7行", 7), (" ", "第8行", 8), (" ", "第9行", 9), ("-", "第10行", 10), ("+", "改过", 10),
                       (" ", "第11行", 11), (" ", "第12行", 12), (" ", "第13行", 13),
                       ("@", "", 0), (" ", "第18行", 18), (" ", "第19行", 19), (" ", "第20行", 20), ("+", "新加", 21)]


def test_the_users_own_words_reach_the_agent(hub, project):
    """不同意时说了怎么改：它停下这一步，照原话在同一件活里接着干，不是只收到一个「不行」。"""
    hub.set("fake", ask="all")
    rt, run = Runner(hub, ["别改 cart.py，改 old.py"]), _run()
    said = rt._run_agent(run, _args(task="改价格", folder=str(project)))
    assert "用户的原话是" in said and "别改 cart.py，改 old.py" in said and "听过 2 句" in said
    assert run.cards[0]["state"] == "done" and len(run.cards) == 1
    assert (project / "cart.py").read_text(encoding="utf-8") == "price = 10\n" and (project / "old.py").exists()
    assert run.cards[0]["steps"][0]["state"] == "failed"
    assert all(b["state"] != "run" for b in hub.terminal(run.cards[0]["term"], 0)["blocks"])


def test_the_question_shows_what_will_change(hub, project):
    (project / "cart.py").write_text("a = 1\nprice = 10\nb = 2\n", encoding="utf-8")
    hub.set("fake", ask="all")
    rt, run = Runner(hub, ["不行", "算了"]), _run()
    rt._run_agent(run, _args(task="改价格", folder=str(project)))
    [shown] = rt.options[0][0]["diff"]
    assert shown["lines"] == [[" ", "a = 1", 1], ["-", "price = 10", 2], ["+", "price = 90", 2], [" ", "b = 2", 3]]
    assert shown["cut"] == 0
    assert "diff" not in rt.options[1][0] and "diff" not in run_agent.ALLOW[0]


@pytest.mark.parametrize(("flag", "fresh", "want"), [("", False, 2), ("--forgets", False, 1), ("", True, 1)])
def test_it_picks_up_the_earlier_talk_after_a_restart(hub, project, tmp_path, flag, fresh, want):
    hub.data["agents"]["fake"]["cmd"] += [flag] if flag else []
    hub.start("fake", project, "说说听过什么")
    hub.close()
    again = hubs.AgentHub(tmp_path / "agents", tmp_path / "node")
    try:
        assert again.last_folder("fake") == project
        turn = again.start("fake", project, "说说听过什么", fresh)
        run_agent.AgentTools._settle(turn)
        assert turn.text.startswith(f"听过 {want} 句")
        again.data["sessions"]["fake"][0]["at"] -= hubs.RESUME + 1
        again.close()
        assert again.last_folder("fake") is None
    finally:
        again.close()


def test_pictures_go_along(hub, project, tmp_path):
    pic = tmp_path / "报错.png"
    pic.write_bytes(b"\x89PNG\r\n")
    rt = Runner(hub)
    assert "收到图 image/png" in rt._run_agent(_run(), _args(task="说说听过什么", folder=str(project), images=[str(pic)]))
    assert "没有「x.png」" in rt._run_agent(_run(), _args(task="说说听过什么", folder=str(project), images=["x.png"]))
    hub.close()
    hub.data["agents"]["fake"]["cmd"].append("--blind")
    assert "看不了图片" in rt._run_agent(_run(), _args(task="说说听过什么", folder=str(project), images=[str(pic)]))


def test_one_file_can_be_undone_alone(hub, project):
    rt, run = Runner(hub, ["删除"]), _run()
    rt._run_agent(run, _args(task="改价格", folder=str(project)))
    store, key = hub.store, run.cards[0]["change"]
    assert store.move(key, True, ["cart.py"]) == (1, [])
    assert (project / "cart.py").read_text(encoding="utf-8") == "price = 10\n" and not (project / "old.py").exists()
    assert store.undone_files(key) == ["cart.py"] and store.undone(key) is False
    assert store.move(key, True) == (1, []) and store.undone(key) is True  # 剩下的一起退，退过的不算「没动」


def test_line_numbers_come_from_the_real_file(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("x\ny\nz\nold\nsame\nsame\n", encoding="utf-8")
    want = [(" ", "x", 1), (" ", "y", 2), (" ", "z", 3), ("-", "old", 4), ("+", "new", 4), (" ", "same", 5), (" ", "same", 6)]
    assert change_of("a.py", [("old", "new")], False, tmp_path).lines == want
    assert change_of("a.py", [("same", "x")], False, tmp_path).lines == [("-", "same", 0), ("+", "x", 0)]  # 有两处：不猜
    f.write_text("x\ny\nz\nnew\nsame\nsame\n", encoding="utf-8")
    assert change_of("a.py", [("old", "new")], True, tmp_path).lines == want
    assert change_of("b.py", [("", "1\n2\n")], False, tmp_path).lines == [("+", "1", 1), ("+", "2", 2)]
