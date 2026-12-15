"""MCP 工具（mcp_call）的硬规矩：清单里有这一项；不是只读的先问过用户；参数对得上它的格式。"""

from __future__ import annotations

from cyber_worker.engine.planner.checks import rule
from cyber_worker.engine.planner.prompt import param_words
from cyber_worker.engine.planner.situation import Rejected, Situation

ARG_ERRORS = 3  # 参数不对时最多说几处


@rule("mcp_call")
def _mcp_call(tool: str, args: dict, s: Situation) -> dict:
    server, name = str(args.get("server") or "").strip(), str(args.get("tool") or "").strip()
    if not s.mcp:
        raise Rejected("现在没有接上的 MCP 工具：要接的话请用户去 设置 › MCP 添加")
    found = next((t for t in s.mcp if t.server == server and t.name == name), None)
    if found is None:
        same = [t for t in s.mcp if t.name == name]
        hint = f"；「{name}」在 {same[0].server} 里" if same else "：照「MCP 工具」清单里的服务器编号和工具名写"
        raise Rejected(f"没有 {server} / {name}{hint}")
    if not found.read_only and not asked_about(found, s.done):
        raise Rejected(f"「{found.title}」会改东西或发出去：先用 ask_user 问用户（问的话里说清要在 {found.server_title} 里"
                       "做什么），用户说好再做")
    given = args.get("args")
    call_args: dict = given if isinstance(given, dict) else {}
    if problems := arg_problems(found.schema, call_args):
        params = param_words(found.schema)
        raise Rejected(f"{found.name} 的参数不对：{'；'.join(problems)}" + (f"。它的参数：{params}" if params else ""))
    return {"server": server, "tool": name, "args": call_args}


def asked_about(t, done) -> bool:
    """这件事里问过用户、问的就是这个服务或这个工具（只问过别的事，不算同意用它改东西）。"""
    names = {x.casefold() for x in (t.server, t.server_title, t.name, t.title) if x and len(x) >= 2}
    asked = (x.split("，用户回答：")[0].casefold() for x in done if x.startswith("问了用户"))
    return any(any(n in q for n in names) for q in asked)


def arg_problems(schema: dict, args: dict) -> list[str]:
    """按工具自己的 JSON Schema 查参数：缺的、类型不对的。schema 本身坏了就不查（交给服务器）。"""
    try:
        from jsonschema import Draft202012Validator
        from jsonschema.exceptions import SchemaError
        Draft202012Validator.check_schema(schema)
    except ImportError:
        return []
    except SchemaError:
        return []
    out = []
    for e in sorted(Draft202012Validator(schema).iter_errors(args), key=lambda e: list(e.path))[:ARG_ERRORS]:
        where = ".".join(str(p) for p in e.path)
        out.append(f"{where + '：' if where else ''}{e.message}")
    return out
