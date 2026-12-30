"""测试用的假智能体：标准输入输出上说 ACP，照收到的话做几件固定的事。"""
import json
import os
import sys
from pathlib import Path

cwd = Path(".")
mode, asked, heard = "auto", 100, []


def send(m):
    print(json.dumps({"jsonrpc": "2.0", **m}), flush=True)


def update(**u):
    send({"method": "session/update", "params": {"sessionId": "s1", "update": u}})


def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit()
    return json.loads(line)


def permit(call):
    global asked
    asked += 1
    send({"id": asked, "method": "session/request_permission", "params": {"sessionId": "s1", "toolCall": call, "options": [
        {"optionId": "yes", "name": "Yes", "kind": "allow_once"}, {"optionId": "no", "name": "No", "kind": "reject_once"}]}})
    while True:
        m = read()
        if m.get("id") == asked:
            return m["result"]["outcome"].get("optionId") == "yes"
        if m.get("method") == "session/cancel":
            return False


def work(text):
    heard.append(text)
    if "说说听过什么" in text or "用户的原话是" in text:
        update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": f"听过 {len(heard)} 句：{text}"})
        return "end_turn"
    if "等着" in text:
        while read().get("method") != "session/cancel":
            pass
        return "cancelled"
    update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "先看看。"})
    call = {"toolCallId": "t1", "kind": "edit", "title": "Edit", "locations": [{"path": str(cwd / "cart.py")}],
            "content": [{"type": "diff", "path": str(cwd / "cart.py"), "oldText": "price = 10", "newText": "price = 90"}]}
    update(sessionUpdate="tool_call", status="pending", **call)
    if mode != "careful" or permit(call):
        (cwd / "cart.py").write_text("price = 90\n", encoding="utf-8")
        update(sessionUpdate="tool_call_update", toolCallId="t1", status="completed")
    call = {"toolCallId": "t2", "kind": "execute", "title": "rm", "rawInput": {"command": "/bin/zsh -lc 'rm old.py'"}}
    update(sessionUpdate="tool_call", status="pending", **call)
    if mode != "careful" or permit(call):
        (cwd / "old.py").unlink()
    update(sessionUpdate="something_new", whatever=1)
    said = f"好了，环境 {os.environ.get('CLAUDECODE')}。\n【改动说明】\ncart.py：价格改对了"
    update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": said})
    return "end_turn"


while True:
    m = read()
    method, rid = m.get("method"), m.get("id")
    if method == "initialize":
        send({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {
            "promptCapabilities": {"image": "--blind" not in sys.argv}, "sessionCapabilities": {"resume": {}}},
            "authMethods": [{"id": "web", "name": "Web"}]}})
    elif method == "session/resume" and "--forgets" in sys.argv:
        send({"id": rid, "error": {"code": -32603, "message": "no such session"}})
    elif method in ("session/new", "session/resume"):
        cwd = Path(m["params"]["cwd"])
        if method == "session/resume":
            heard.append("以前的")
        if "--signed-out" in sys.argv:
            send({"id": rid, "error": {"code": -32000, "message": "Authentication required"}})
            continue
        send({"id": rid, "result": {"sessionId": "s1", "configOptions": [
            {"id": "mode", "category": "mode", "currentValue": "auto", "options": [{"value": "auto"}, {"value": "careful"}]},
            {"id": "model", "category": "model", "currentValue": "big",
             "options": [{"value": "big", "name": "Big"}, {"value": "small", "name": "Small"}]}]}})
    elif method == "session/set_config_option":
        if m["params"]["configId"] == "mode":
            mode = m["params"]["value"]
        send({"id": rid, "result": {}})
    elif method == "session/prompt":
        for x in m["params"]["prompt"][1:]:
            update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": f"收到图 {x['mimeType']}。"})
        send({"id": rid, "result": {"stopReason": work(m["params"]["prompt"][0]["text"])}})
    elif rid is not None:
        send({"id": rid, "error": {"code": -32601, "message": "Method not found"}})
