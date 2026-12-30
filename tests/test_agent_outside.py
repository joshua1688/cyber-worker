"""在终端里打开：命令写对、在那个文件夹里开、编号里夹带别的一律不认。"""
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from test_agents import Runner, _args, _run, hub, project  # noqa: F401 —— 同一个假智能体

from cyber_worker.infra.agents import outside
from cyber_worker.studio.commands.agents import open_terminal

ID = "01a2c4d1-33eb-7890-880a-dbd72e2ed725"


def test_uses_the_users_own_program_then_the_bundled_one(tmp_path, monkeypatch):
    monkeypatch.setattr(outside.shutil, "which", lambda name, path=None: f"/usr/bin/{name}")
    assert outside.command_of("claude", ID, tmp_path) == ["/usr/bin/claude", "--resume", ID]
    assert outside.command_of("codex", ID, tmp_path) == ["/usr/bin/codex", "resume", ID]
    monkeypatch.setattr(outside.shutil, "which", lambda name, path=None: None)
    monkeypatch.setattr(outside.sys, "platform", "darwin")
    assert outside.command_of("codex", ID, tmp_path) is None
    for d in ("node_modules/.bin", "vendor/bin"):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "codex").write_text("")
    assert outside.command_of("codex", ID, tmp_path) == [str(tmp_path / "vendor/bin/codex"), "resume", ID]


@pytest.mark.parametrize(("key", "session"), [
    ("gemini", ID), ("codex", ""), ("codex", "--help-me-now"), ("claude", "abc; rm -rf ~")])
def test_anything_odd_is_refused(key, session, tmp_path, monkeypatch):
    monkeypatch.setattr(outside.shutil, "which", lambda name, path=None: "/usr/bin/x")
    assert outside.command_of(key, session, tmp_path) is None


def test_opens_in_the_folder_even_with_odd_names(tmp_path, monkeypatch):
    monkeypatch.setattr(outside.sys, "platform", "darwin")
    ran = []
    monkeypatch.setattr(outside.subprocess, "run", lambda cmd, **k: ran.append(cmd))
    folder, script = tmp_path / "it's a; shop", tmp_path / "agents" / "resume.command"
    folder.mkdir()
    outside.open_in(folder, ["/bin/pwd"], script)
    assert ran == [["open", str(script)]]
    monkeypatch.undo()
    text = script.read_text(encoding="utf-8").replace("clear\n", "")
    got = subprocess.run(["/bin/sh", "-c", text], capture_output=True, text=True, check=True)
    assert Path(got.stdout.strip()).resolve() == folder.resolve()


def test_the_button_hands_the_finished_talk_over(hub, project, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr(outside, "command_of", lambda key, session, home: ["x", session] if session else None)
    monkeypatch.setattr(outside, "open_in", lambda folder, cmd, script: opened.append((folder, cmd)))
    ctx = NS(st=NS(app=NS(agents=hub)))
    with pytest.raises(ValueError, match="接不上"):
        open_terminal(ctx, {"agent": "fake"})
    run = _run()
    Runner(hub, ["算了"])._run_agent(run, _args(task="改价格", folder=str(project)))
    card = run.cards[0]
    assert card["agent"] == "fake" and card["session"] == "s1"
    assert "shop" in open_terminal(ctx, {"agent": card["agent"], "session": card["session"]}).say
    assert opened == [(project, ["x", "s1"])] and hub.current("fake") is None  # 我们这边的会话关了，不两边同时写
    with pytest.raises(ValueError, match="接不上"):
        open_terminal(ctx, {"agent": "fake", "session": "别的"})


def test_not_while_it_is_still_working(hub, project, monkeypatch):  # noqa: F811
    monkeypatch.setattr(outside, "command_of", lambda key, session, home: ["x", session])
    monkeypatch.setattr(outside, "open_in", lambda *a: pytest.fail("还在干活，不能开"))
    turn = hub.start("fake", project, "等着")
    with pytest.raises(ValueError, match="还在干活"):
        open_terminal(NS(st=NS(app=NS(agents=hub))), {"agent": "fake"})
    turn.cancel()
