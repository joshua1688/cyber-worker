"""MCP 客户端：粘贴识别、常用清单、真连一个本机服务器、规划器的规矩、助手调用。"""
from __future__ import annotations

import sys
import textwrap
from types import SimpleNamespace

import pytest

from cyber_worker.automation.live import LiveRunner
from cyber_worker.engine.planner import Rejected, Situation, check
from cyber_worker.engine.planner.prompt import mcp_lines
from cyber_worker.engine.ports.mcp import McpUnavailable, ToolInfo, ToolOutcome
from cyber_worker.infra.mcp import catalog, paste
from cyber_worker.infra.mcp.hub import McpHub
from cyber_worker.infra.mcp.link import plain


@pytest.mark.parametrize(("text", "key", "spec"), [
    ('{"mcpServers": {"weather": {"command": "node", "args": ["w.js"], "type": "stdio"}}}', "weather",
     {"command": "node", "args": ["w.js"]}),
    ('"fetch": {"command": "uvx", "args": ["mcp-server-fetch"]},', "fetch", {"command": "uvx", "args": ["mcp-server-fetch"]}),
    ("npx -y @modelcontextprotocol/server-filesystem /tmp", "filesystem",
     {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]}),
    ("TOKEN=1 docker run -i --rm ghcr.io/github/github-mcp-server", "github",
     {"command": "docker", "args": ["run", "-i", "--rm", "ghcr.io/github/github-mcp-server"], "env": {"TOKEN": "1"}}),
    ("python /a/weather_tools.py", "weather-tools", {"command": "python", "args": ["/a/weather_tools.py"]}),
    ("https://mcp.amap.com/mcp?key=x", "amap", {"url": "https://mcp.amap.com/mcp?key=x"}),
    ("https://example.com/sse", "example", {"url": "https://example.com/sse", "type": "sse"}),
    ("http://127.0.0.1:8931/mcp", "127-0-0-1-8931", {"url": "http://127.0.0.1:8931/mcp"}),
])
def test_paste_reads_config_command_and_url(text, key, spec):
    [(got_key, got)] = paste.parse(text, {})
    assert got_key == key
    assert {k: v for k, v in got.items() if k != "title"} == spec


@pytest.mark.parametrize(("text", "name"), [
    ("TOKEN=1 docker run -i --rm -e TOKEN ghcr.io/github/github-mcp-server", "github"),
    ("node /home/me/weather-mcp/build/index.js", "weather"),
    ("npx -y mcp-remote https://mcp.linear.app/sse", "linear"),
    ("uv run python /a/demo_server.py", "demo-server"),
])
def test_paste_names_skip_launchers(text, name):
    assert paste.parse(text, {})[0][0] == name


def test_paste_names_never_clash_and_bad_input_says_how():
    assert paste.parse("uvx mcp-server-fetch", {"fetch": {}})[0][0] == "fetch-2"
    for bad in ("", "{broken", '{"x": {"args": []}}', 'npx "oops'):
        with pytest.raises(ValueError):
            paste.parse(bad, {})


def test_catalog_entry_builds_a_standard_spec_and_needs_its_fields():
    amap = catalog.find("amap")
    assert amap.spec({"key": "k1"})["url"].endswith("key=k1")
    with pytest.raises(ValueError, match="还没填"):
        amap.spec({})
    assert catalog.find("feishu").spec({"app_id": "cli_1", "secret": "s1"})["args"][-4:] == ["-a", "cli_1", "-s", "s1"]
    assert catalog.find("rail12306").spec({})["args"] == ["-y", "12306-mcp"]  # 不用填东西


def test_feishu_reads_are_read_only_and_writes_ask_first():
    lark = catalog.find("feishu")
    assert lark.reads_only("docx.v1.document.rawContent") and lark.reads_only("bitable_v1_appTableRecord_search")
    assert not lark.reads_only("im.v1.message.create") and not lark.reads_only("bitable.v1.appTableRecord.update")


def test_http_errors_become_plain_words():
    err = SimpleNamespace(error=SimpleNamespace(message="Not Found"))
    assert "没有 MCP 服务" in plain(type("MCPError", (Exception,), {"error": err.error})())


SERVER = textwrap.dedent('''
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations
    app = MCPServer("demo")

    @app.tool(description="Add two numbers", annotations=ToolAnnotations(readOnlyHint=True))
    def add(a: int, b: int) -> int:
        return a + b

    @app.tool(description="Fails")
    def boom() -> str:
        raise ValueError("nope")

    app.run()
''')


def test_hub_connects_lists_calls_and_switches_tools(tmp_path):
    script = tmp_path / "demo_server.py"
    script.write_text(SERVER, encoding="utf-8")
    hub = McpHub(tmp_path / "mcp.json", tmp_path / "logs")
    try:
        [key] = hub.add_pasted(f"{sys.executable} {script}")
        [st] = hub.status()
        assert st["state"] == "ok", st["error"]
        assert {t["name"]: t["read_only"] for t in st["tools"]} == {"add": True, "boom": False}
        assert hub.call(key, "add", {"a": 2, "b": 3}) == ToolOutcome("5")
        assert hub.call(key, "boom", {}).error
        hub.set_tool(key, "boom", False)
        assert [t.name for t in hub.tools()] == ["add"]
        with pytest.raises(McpUnavailable, match="关掉了"):
            hub.call(key, "boom", {})
        assert '"disabledTools"' in (tmp_path / "mcp.json").read_text(encoding="utf-8")
    finally:
        hub.close()


def test_missing_program_says_what_to_install(tmp_path):
    hub = McpHub(tmp_path / "mcp.json", tmp_path / "logs")
    hub.add_pasted("definitely-not-a-program-xyz --stdio")
    [st] = hub.status()
    assert st["state"] == "error" and "找不到命令" in st["error"]


ADD = ToolInfo("demo", "演示", "add", "加法", "两个数相加",
               {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"]},
               read_only=True)
NOTE = ToolInfo("demo", "演示", "make_note", "记一条", "写一条笔记",
                {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})


def _call(tool, args):
    return {"think": "用工具", "tool": "mcp_call", "args": {"server": "demo", "tool": tool, "args": args}}


def test_planner_rules_for_mcp_call():
    s = Situation(task="帮我算一下", mcp=(ADD, NOTE))
    assert check(_call("add", {"a": 1, "b": 2}), s).args == {"server": "demo", "tool": "add", "args": {"a": 1, "b": 2}}
    with pytest.raises(Rejected, match="参数不对"):
        check(_call("add", {"a": "一"}), s)
    with pytest.raises(Rejected, match="没有 demo / nope"):
        check(_call("nope", {}), s)
    with pytest.raises(Rejected, match="ask_user"):  # 会改东西的先问
        check(_call("make_note", {"text": "x"}), s)
    other = Situation(task=s.task, mcp=s.mcp, done=("问了用户「发哪个视频？」，用户回答：记一条也行",))
    with pytest.raises(Rejected, match="ask_user"):  # 问的是别的事，不算同意
        check(_call("make_note", {"text": "x"}), other)
    asked = Situation(task=s.task, mcp=s.mcp, done=("问了用户「记一条笔记行吗？」，用户回答：行",))
    assert check(_call("make_note", {"text": "x"}), asked).tool == "mcp_call"
    with pytest.raises(Rejected, match="设置 › MCP"):
        check(_call("add", {"a": 1, "b": 2}), Situation(task="帮我算一下"))


def test_many_tools_list_short_and_bad_args_name_the_params():
    many = tuple(ToolInfo("gh", "GitHub", f"t{i}", f"工具{i}", "说明" * 30, ADD.schema, True) for i in range(20))
    lines = mcp_lines(Situation(task="", mcp=many))
    assert not any("参数：" in x for x in lines) and all(len(x) < 60 for x in lines[2:])
    with pytest.raises(Rejected, match="它的参数：a\\*、b\\*"):
        check({"think": "", "tool": "mcp_call", "args": {"server": "gh", "tool": "t1", "args": {}}},
              Situation(task="", mcp=many))


def test_catalog_marks_tools_that_only_read():
    from cyber_worker.infra.mcp.hub import read_only
    tool = SimpleNamespace(name="maps_weather", annotations=None)
    assert read_only(tool, {"catalog": "amap"})
    assert not read_only(tool, {})
    assert read_only(SimpleNamespace(name="API-get-user", annotations=None), {"catalog": "notion"})
    assert not read_only(SimpleNamespace(name="API-patch-page", annotations=None), {"catalog": "notion"})


def test_prompt_lists_tools_by_server():
    lines = mcp_lines(Situation(task="", mcp=(ADD, NOTE)))
    assert "【demo】演示" in lines
    assert any(x.startswith("- add：加法") and "只看" in x and "a*" in x for x in lines)
    assert any(x.startswith("- make_note") and "先 ask_user" in x for x in lines)


class FakeServers:
    def __init__(self, got):
        self.got, self.calls = got, []

    def tools(self):
        return [ADD]

    def call(self, server, tool, args, timeout=120.0):
        self.calls.append((server, tool, args))
        if isinstance(self.got, Exception):
            raise self.got
        return self.got


def _run(tmp_path, got):
    r = LiveRunner(None)
    r.capture_dir = tmp_path
    r.mcp = FakeServers(got)
    r._begin = lambda *a, **k: None
    return r, r._mcp_call(None, SimpleNamespace(args={"server": "demo", "tool": "add", "args": {"a": 1}}, think=""))


def test_assistant_call_fences_the_result_and_keeps_images(tmp_path):
    r, said = _run(tmp_path, ToolOutcome("3", ((".png", b"\x89PNG"),)))
    assert r.mcp.calls == [("demo", "add", {"a": 1})]
    assert said.startswith("add 的结果") and "3" in said and "截图编号" in said
    assert list(tmp_path.rglob("*.png"))
    assert "失败" in _run(tmp_path, ToolOutcome("坏了", error=True))[1]
    assert "没连上" in _run(tmp_path, McpUnavailable("演示 现在没连上"))[1]


def test_node_is_downloaded_once_checked_and_unpacked(tmp_path, monkeypatch):
    import hashlib
    import io
    import json
    import tarfile

    from cyber_worker.infra.mcp import node
    monkeypatch.setattr(node.sys, "platform", "darwin")
    monkeypatch.setattr(node.platform, "machine", lambda: "arm64")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        data = b"#!/bin/sh\n"
        info = tarfile.TarInfo("node-v1.0.0-darwin-arm64/bin/node")
        info.size, info.mode = len(data), 0o755
        t.addfile(info, io.BytesIO(data))
    archive = buf.getvalue()
    name = "node-v1.0.0-darwin-arm64.tar.gz"
    pages = {node.DIST + "index.json": json.dumps([{"version": "v2.0.0", "lts": False},
                                                   {"version": "v1.0.0", "lts": "Iron"}]).encode(),
             f"{node.DIST}v1.0.0/SHASUMS256.txt": f"{hashlib.sha256(archive).hexdigest()}  {name}\n".encode()}
    fetched = []

    def download(url, dst, *a, sha256="", **k):
        fetched.append(url)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(archive)
        assert hashlib.sha256(archive).hexdigest() == sha256
        return dst

    monkeypatch.setattr(node.fetch, "download", download)
    got = node.ensure(tmp_path, get=pages.__getitem__)
    assert got == tmp_path / "current" / "bin" and (got / "node").stat().st_mode & 0o111
    assert fetched == [f"{node.DIST}v1.0.0/{name}"]             # 挑的是 LTS
    assert node.ensure(tmp_path, get=pages.__getitem__) == got and len(fetched) == 1  # 下好了不再下
