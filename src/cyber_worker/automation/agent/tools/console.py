"""在命令行窗口里敲命令：按下回车就等它出完，新出来的内容整段交回去，不用再看一遍画面、也不用滚。"""

from __future__ import annotations

import re
import time
from typing import Any

from cyber_worker.automation.agent.base import LiveError, Recorded
from cyber_worker.automation.agent.common import ATTACH_HINT
from cyber_worker.engine import choice, planner, shell_risk, tui

CHUNK = 12          # 一次敲上去几个字
RUN_WAIT = 20.0     # 按回车后最多等多久：还没完就先把看到的交回去
WATCH_WAIT = 60.0   # 盯着某几个字时最多等多久
MOVE_GAP = 0.15     # 在菜单里挪一格，等箭头画出来
WAIT_MAX = 60.0     # wait 最多等多久：一出完就回来
LONG_LINES = 15     # 这么多行以上：告诉它可以由程序原样附给用户


ENTER = {"enter", "return", "回车"}
REMOVE_ASK = "要执行这条会删东西的命令吗？\n{command}"
REMOVE_CHOICES: list[dict] = [{"title": "删除", "detail": "命令行里删掉的不进回收站，找不回来", "danger": True},
                  {"title": "算了", "detail": "不执行，留着"}]


def active(driver) -> bool:
    """正在用的窗口是命令行。"""
    return isinstance(getattr(driver, "console_text", lambda: None)(), str)


def handled(rt, run, d, driver, variables: dict, done: list[str], rec) -> bool:
    """正在用的是命令行、要做的是打字 / 按键 / 等：在这里做完，返回 True。"""
    if d.tool not in ("type", "press_key", "wait") or d.args.get("until"):
        return False
    if not active(driver):
        return False
    a = d.args
    if d.tool == "type":
        if isinstance(a.get("inputs"), dict):
            variables.update({k: str(v) for k, v in a["inputs"].items() if k in variables})
        text = str(a.get("text", ""))
        step = rt._begin(run, f"输入 {rt._fill(text, variables)}", d.think)
        what = f"敲 {text}"
    elif d.tool == "press_key":
        step = rt._begin(run, f"按 {a.get('key', '')}", d.think, "key")
        what = f"按 {a.get('key', '')}"
    else:
        step = rt._begin(run, "等命令出结果", d.think)
        what = "等命令出结果"
    rt._check()
    shot = rec.before(driver) if rec and d.tool != "wait" else None
    try:
        if d.tool == "type":
            filled, shown = rt._unseal(rt._fill(text, variables), driver)
        menu: tui.Menu | None = driver.console_menu() if d.tool != "wait" else None
        chosen = None
        if menu is not None and (d.tool == "type" or str(a.get("key", "")).casefold() in ENTER):
            chosen = menu.find(filled) if d.tool == "type" else menu.at
            command = approving(menu, chosen) if chosen is not None else ""
            if command and (no := refused(rt, run, command)):
                step.failed, step.think = True, "你没让删，没有同意它"
                done.append(f"{what} {no}。它还停在那里等，选不同意的那一项")
                return True
        if d.tool == "type" and menu is not None and chosen is not None:
            pick(rt, driver, menu, chosen)
            step.hit = True
            what = f"选了「{menu.options[chosen]}」"
        elif d.tool == "type":
            if no := refused(rt, run, shown):
                step.failed, step.think = True, "你没让删，这条没执行"
                done.append(f"{what} {no}")
                return True
            if rec and shell_risk.removes(filled):  # 存成工作流，回放时就没人问了
                rec.mixed = True
            for i in range(0, len(filled), CHUNK):
                rt._check()
                driver.type_char(filled[i:i + CHUNK])
                rt._typed(step, shown[i:i + CHUNK], driver)
            if shot is not None:
                rec.steps.append(Recorded(f"输入 {text}", shot, text=text))
            if not a.get("enter") and chosen is None:
                done.append(f"{what}（还没按 Enter，没有执行）")
                return True
        key = "Enter" if d.tool == "type" else str(a.get("key", ""))
        if d.tool == "press_key" and menu is None and key.casefold() in ENTER:
            # 按方向键翻出来的旧命令、分几次敲的：看这一行现在是什么
            line = shell_risk.typed_part((driver.console_text() or "").rsplit("\n", 1)[-1])
            if not any(ok.rsplit("\n", 1)[-1] in line for ok in run.removal_ok) and (no := refused(rt, run, line)):
                driver.press_key("ctrl+c")  # 敲着的那行清掉，免得下一条接在它后面
                step.failed, step.think = True, "你没让删，这条没执行"
                done.append(f"{what} {no}")
                return True
        if d.tool != "wait" and not (d.tool == "type" and chosen is not None):
            driver.press_key(key)
            step.hit = True
            if shot is not None:
                rec.steps.append(Recorded(f"按 {key}", shot, key=key.casefold()))
            if getattr(d, "quick", False):
                done.append(what)
                return True
        watch = str(a.get("watch") or "")
        asked = min(max(float(a.get("seconds") or RUN_WAIT), 1.0), WAIT_MAX) if d.tool == "wait" else RUN_WAIT
        wait = WATCH_WAIT if watch else asked
        out, running, asking = driver.console_output(wait, rt._check, watch)
    except LiveError as e:
        step.failed, step.think = True, str(e)
        done.append(f"{what} 失败：{e}")
        return True
    finally:
        rt._touch()
    how = f"出现「{watch}」了，马上回来的" if watch and watch in out.partition("\n")[2] else state(running, asking, wait)
    now = driver.console_menu() if asking else None
    if now is not None:
        how += choices(now)
    if rec and asking in ("menu", "screen"):  # 一来一回的对话每次都不同，存成工作流没法回放
        rec.mixed = True
    done.append(f"{what}（{how}）。新出来的内容{given(rt, run, out)}")
    return True


def refused(rt, run, command: str) -> str:
    """会删东西的命令，执行前由程序问用户，写的就是要执行的那条，不靠模型自觉。可以执行返回空，不行返回怎么告诉模型。"""
    if not shell_risk.removes(command) or command in run.removal_ok:
        return ""
    if run.unattended:
        return "没执行：这条会删东西，用户现在不在，不能替他决定。别换别的办法删，照实告诉用户"
    question = REMOVE_ASK.format(command=command)
    reply = rt._wait_answer(run, question, REMOVE_CHOICES)
    if reply is None:
        return "没执行：这条会删东西，问了用户，一直没等到回答。别换别的办法删，照实告诉用户"
    if choice.pick(reply, REMOVE_CHOICES) == 0:
        run.removal_ok.append(command)
        return ""
    run.turned_down = True
    return f"没执行。问了用户「{question}」，用户回答：{reply}。照他说的办，别换别的办法删"


def approving(menu: tui.Menu, i: int) -> str:
    """选第 i 项等于同意执行一条会删东西的命令：返回那条命令。"""
    if menu.declines(i):
        return ""
    return next((c for c in (x.lstrip("$ ") for x in menu.ask) if shell_risk.removes(c)), "")


def pick(rt, driver, menu: tui.Menu, i: int) -> None:
    """把箭头挪到第 i 项，看准了再按回车。"""
    want = menu.options[i]
    for _ in range(len(menu.options) * 2):
        now = driver.console_menu()
        if now is None:
            raise LiveError("菜单不见了，没有选：先看一眼现在是什么")
        if now.options[now.at] == want:
            driver.press_key("Enter")
            return
        if want not in now.options:
            raise LiveError("菜单变了，没有选：先看一眼现在有哪几项")
        rt._check()
        driver.press_key("Down" if now.options.index(want) > now.at else "Up")
        time.sleep(MOVE_GAP)
    raise LiveError(f"箭头没能挪到「{want}」，没有选")


def choices(menu: tui.Menu) -> str:
    """它让人选时告诉模型怎么办。"""
    numbers = menu.numbers or tuple(str(i + 1) for i in range(len(menu.options)))
    listed = "；".join(f"{n} {o}" for n, o in zip(numbers, menu.options, strict=True))
    return (f"。它在让人选（箭头停在「{menu.options[menu.at]}」，不代表该选它）：{listed}。用户交代过怎么选就照办；没交代过，"
            "用 ask_user 把它问的事、每一项和它写的理由讲明白，它标了推荐的照标，让用户选。"
            "选定后 type 那一项的序号，程序会挪过去按 Enter")


def state(running: str | None, asking: str, wait: float) -> str:
    if running == "":
        return "执行完了，回到了提示符"
    if asking == "menu":
        return f"{running or '它'} 停下来了"
    if asking == "screen":
        return f"{running or '它'} 停下来了，在等你说下一句：type 带 enter，要它停按 Escape"
    if asking:
        return f"{running or '它'} 在等输入：照它问的 type 再按 Enter，不想继续按 ctrl+c" if running else "停下来了，在等输入"
    return f"等了 {wait:.0f} 秒，{running or '它'} 还在跑：用 wait 接着等（一出完就回来），要它停按 ctrl+c"


def sealed(rt, text: str) -> str:
    """给过的保密内容回显出来的：换成圆点。"""
    secrets: dict[str, Any] = getattr(rt._w, "secrets", None) or {}
    for s in secrets.values():
        if s.get("value"):
            text = text.replace(s["value"], "•" * len(s["value"]))
    return text


def given(rt, run, text: str) -> str:
    text = re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", sealed(rt, text)).strip("\n")
    if not text:
        return "：没有"
    lines = text.split("\n")
    body = lines[1:-1] if len(lines) > 2 else lines  # 去掉敲的那行和最后的提示符
    hint = ""
    if len(lines) >= LONG_LINES:
        run.found = ["```", *body, "```"]
        hint = f"\n{ATTACH_HINT}"
    return f"（{len(lines)} 行，全在这里）：\n{planner.as_data(text)}{hint}"


def whole(rt, run, d, driver) -> str | None:
    """read_all：命令行的全部内容一次就能读到，不滚。不是命令行返回 None。"""
    text = getattr(driver, "console_text", lambda: None)()
    if not isinstance(text, str):
        return None
    rt._begin(run, "读命令行的全部内容", d.think)
    text = driver.console_all() or text
    rt._touch()
    return f"命令行从头到尾的内容{given(rt, run, text)}"
