"""会员登录用哪份官方程序：用户自己装的优先，没有就用 设置 › 智能体 装的那份。"""
import pytest

from cyber_worker.infra.llm import providers, subscription


@pytest.fixture
def nothing_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(subscription.shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr(subscription, "_found", {})
    monkeypatch.setenv(subscription.PROGRAMS_ENV, str(tmp_path))
    return tmp_path


def test_the_program_installed_for_agents_also_signs_in(nothing_installed):
    assert subscription.codex_cli() is None
    assert subscription.account(subscription.CHATGPT)["state"] == "missing"
    program = nothing_installed / "codex" / "node_modules" / "vendor" / "bin" / "codex"
    program.parent.mkdir(parents=True)
    program.write_text("")
    assert subscription.codex_cli() == str(program)  # 装好马上就认得，不用重启
    program.unlink()
    assert subscription.codex_cli() is None  # 卸掉了也马上知道


def test_missing_program_says_install_it_not_reinstall_the_app(nothing_installed, monkeypatch):
    monkeypatch.setattr(subscription, "claude_cli", lambda: None)
    note = subscription.account(subscription.CLAUDE)["note"]
    assert "官方程序" in note and "重新安装" not in note


@pytest.mark.parametrize("name", ["qwen", "openai"])
def test_models_that_cannot_chat_are_never_picked(name):
    listed = ["text-embedding-v4", "qwen3-tts-flash", "gpt-image-2", "whisper-1", "chat-model"]
    got = providers.usable(providers.BY_ID[name], listed)
    assert got == ["chat-model"]
