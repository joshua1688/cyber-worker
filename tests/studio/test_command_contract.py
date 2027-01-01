"""命令的契约（docs/commands.md）：页面上每个能点的控件要么走命令（data-command），要么写明是纯界面（data-ui）；
页面上用到的命令都登记了，页面命令都有页面上的做法，页面上登记的做法都是登记过的命令。"""
from __future__ import annotations

import re
from pathlib import Path

from cyber_worker.studio import commands

STATIC = Path(__file__).resolve().parents[2] / "src" / "cyber_worker" / "studio" / "static"
# 能点的控件：按钮、role=button、开关、下拉框
CONTROL = re.compile(r"<(button|select)\b|<input\b[^>]*type=\"?(checkbox|radio)|role=\"button\""
                     r"|createElement\(\"(button|select)\"\)")
# 纯界面（data-ui 的值）：关掉 / 取消、展开收起、翻页切换、在表单里先选着（还没保存）、帮着输入（数字加减、录按键）、
# 只是看（放大看图、播放器控制）、引导（新手引导的下一步）、复制到剪贴板、打开表单（填完点保存才算数）
UI_REASONS = {"close", "toggle", "nav", "pick", "input", "view", "tour", "copy", "open"}
# 还没接命令也没写 data-ui 的控件：文件 → 个数，只减不增（做完是空的）
LEGACY: dict[str, int] = {}


def _sources() -> list[Path]:
    return sorted(p for p in STATIC.rglob("*") if p.suffix in (".js", ".html"))


def _code(p: Path) -> str:
    """去掉 // 注释（注释里会提到 data-command="编号" 这种写法）；网址里的 :// 不算。"""
    return re.sub(r"(^|\s)//[^\n]*", r"\1", p.read_text(encoding="utf-8"), flags=re.M)


def _tag_at(text: str, start: int) -> str:
    """从 start 起到这个标签的 > 为止（模板字符串里的 ${…} 跳过，里面也可能有 >）。createElement 的看后面几行。"""
    if text.startswith("createElement", start):
        return text[start:start + 400]
    depth, i = 0, start
    while i < len(text):
        if text.startswith("${", i):
            depth += 1
            i += 2
            continue
        c = text[i]
        if c == "}" and depth:
            depth -= 1
        elif c == ">" and not depth:
            return text[start:i]
        i += 1
    return text[start:]


def untagged() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for p in _sources():
        text = _code(p)
        for m in CONTROL.finditer(text):
            start = text.rfind("<", 0, m.start() + 1) if m.group(0).startswith("role") else m.start()
            tag = _tag_at(text, start)
            if re.search(r"data-command|dataset\.command|data-ui=|dataset\.ui", tag):
                continue
            out.setdefault(str(p.relative_to(STATIC)), []).append(tag[:120].replace("\n", " "))
    return out


def test_every_control_runs_a_command_or_says_it_is_ui_only():
    got = {f: len(v) for f, v in untagged().items()}
    grew = {f: (n, LEGACY.get(f, 0)) for f, n in got.items() if n > LEGACY.get(f, 0)}
    assert not grew, f"这些文件里有新加的控件没接命令（data-command）也没写 data-ui：{grew}"
    stale = {f: n for f, n in LEGACY.items() if got.get(f, 0) < n}
    assert not stale, f"LEGACY 里的数可以改小了（只减不增）：{ {f: got.get(f, 0) for f in stale} }"


def test_ui_only_reasons_are_known():
    for p in _sources():
        for reason in re.findall(r"data-ui=\"([^\"$]*)\"", _code(p)):
            assert reason in UI_REASONS, f"{p.name}：data-ui=\"{reason}\" 不在 {UI_REASONS} 里"


def test_commands_used_on_pages_are_registered_and_page_commands_have_a_handler():
    catalog = commands.load()
    used, handled = set(), set()
    for p in _sources():
        text = _code(p)
        used |= set(re.findall(r"data-command=['\"]([\w.]+)['\"]", text))
        used |= set(re.findall(r"dataset\.command = ['\"]([\w.]+)['\"]", text))
        used |= set(re.findall(r"Commands\.(?:run|server)\(\"([\w.]+)\"", text))
        handled |= set(re.findall(r"Commands\.on\(\"([\w.]+)\"", text))
    assert not used - set(catalog), f"页面上用了没登记的命令：{used - set(catalog)}"
    assert not handled - set(catalog), f"页面上写了做法、但没登记的命令：{handled - set(catalog)}"
    no_handler = {c for c, s in catalog.items() if s.scope == "page"} - handled
    assert not no_handler, f"页面命令没有页面上的做法（Commands.on）：{no_handler}"


def test_every_command_says_what_it_does_and_how_to_call_it():
    for cid, spec in commands.load().items():
        assert re.fullmatch(r"[a-z]+(\.[a-z_]+)+", cid), cid
        assert spec.title.strip(), f"{cid} 没有说明"
        assert spec.params.get("type") == "object", cid
        for name, p in (spec.params.get("properties") or {}).items():
            assert p.get("description") or p.get("enum"), f"{cid} 的参数 {name} 没写说明"
        assert set(spec.params.get("required") or []) <= set(spec.params.get("properties") or {}), cid


def test_every_page_loads_the_shared_rate_limits_and_buttons_ignore_repeat_clicks():
    """防抖、节流、连点只有 rate-limit.js 一份：用到 common.js 的页面都先加载它；按钮的总入口用它挡连点。"""
    pages = [p for p in STATIC.rglob("*.html") if "/static/common.js" in p.read_text(encoding="utf-8")]
    assert pages
    for p in pages:
        html = p.read_text(encoding="utf-8")
        assert 0 < html.find("/static/rate-limit.js") < html.find("/static/common.js"), p.name
    common = (STATIC / "common.js").read_text(encoding="utf-8")
    assert "singleFlight(" in common[common.index("function runFrom("):common.index("function act(")]
    again = [p.name for p in _sources() if p.name != "rate-limit.js"
             and re.search(r"function (debounce|throttle|singleFlight)\b|const (debounce|throttle) =", _code(p))]
    assert not again, f"这些文件自己又写了一份：{again}"


def test_undo_is_a_button_in_the_shared_toast():
    """能撤销的提示都带「撤销」按钮（common.js 的 toast / undoToast），不只写一句「可以撤销」，也不另外拼一个提示。"""
    for p in sorted(STATIC.rglob("*.js")):
        code = _code(p)
        assert "可以撤销`" not in code and '可以撤销"' not in code, f"{p.name}：提示里给「撤销」按钮，不要只写字"
        if p.name != "common.js":
            assert not re.search(r'className = "toast["\s]', code), f"{p.name}：用 toast()，不要自己拼提示"
