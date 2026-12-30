"""命令行窗口：敲命令、等出完、把新出来的内容整段交回去。"""

from types import SimpleNamespace

import numpy as np
import pytest

from cyber_worker.automation.agent.tools import console as tools
from cyber_worker.automation.agent.tools import console_shot
from cyber_worker.automation.io.mac import console
from cyber_worker.engine import tui


def test_fresh_output_is_only_what_came_after():
    before = "旧的一行\n~ % "
    assert console.fresh(before, "旧的一行\n~ % ls\na.txt\n~ %") == "~ % ls\na.txt\n~ %"


def test_fresh_output_after_old_lines_were_dropped():
    """滚动记录有上限：最前面的被丢掉了，照旧的结尾接上。"""
    before = "\n".join(f"第 {i} 行" for i in range(20)) + "\n~ %"
    now = "\n".join(f"第 {i} 行" for i in range(8, 20)) + "\n~ % date\n2026\n~ %"
    assert console.fresh(before, now) == "~ % date\n2026\n~ %"


def test_fresh_output_after_the_screen_was_cleared():
    assert console.fresh("a\nb\nc\n~ %", "~ % 新的") == "~ % 新的"


@pytest.mark.parametrize(("rows", "want"), [
    ("10 1 10 0 ?? Terminal\n11 10 11 12 ttys001 login\n12 11 12 12 ttys001 -zsh", (True, "")),
    ("10 1 10 0 ?? Terminal\n11 10 11 13 ttys001 login\n12 11 12 13 ttys001 -zsh\n13 12 13 13 ttys001 /usr/bin/python3",
     (True, "python3")),
    ("10 1 10 0 ?? Terminal\n11 10 11 13 ttys001 login\n12 11 12 13 ttys001 -zsh\n13 12 13 13 ttys001 (bash)", (True, None)),
    ("10 1 10 0 ?? Notes\n12 1 12 12 ttys001 -zsh", (False, None)),  # 别的程序的终端不算它的
])
def test_who_is_in_front(monkeypatch, rows, want):
    monkeypatch.setattr(console.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=rows))
    assert console.terminal(10) == want


class Shell:
    """假的命令行：按回车时把下一段输出交出来。"""

    def __init__(self, *outputs):
        self.outputs, self.typed, self.keys = list(outputs), "", []

    def console_text(self):
        return "~ %"

    def console_menu(self):
        return None

    def type_char(self, ch):
        self.typed += ch

    def press_key(self, key):
        self.keys.append(key)

    def console_output(self, wait, alive, watch=""):
        alive()
        return self.outputs.pop(0)


def act(driver, tool, secrets=None, **args):
    run, done = SimpleNamespace(found=[], removal_ok=[], unattended=False), []
    step = SimpleNamespace(hit=False, failed=False, think="")
    rt = SimpleNamespace(_begin=lambda *a: step, _check=lambda: None, _touch=lambda: None, _typed=lambda *a: None,
                         _fill=lambda text, v: text, _unseal=lambda text, d: (text, text),
                         _w=SimpleNamespace(secrets=secrets or {}))
    used = tools.handled(rt, run, SimpleNamespace(tool=tool, args=args, think=""), driver, {}, done, None)
    return used, "".join(done), run


def test_typing_does_not_run_it_and_enter_gives_the_output():
    shell = Shell(("~ % wc -l a.txt\n42 a.txt\n~ %", "", False))
    assert "没有执行" in act(shell, "type", text="wc -l a.txt | sort -n")[1]
    assert shell.typed == "wc -l a.txt | sort -n"
    _, said, run = act(shell, "press_key", key="Enter")
    assert "执行完了" in said and "42 a.txt" in said and shell.keys == ["Enter"] and not run.found


def test_a_question_and_a_slow_command_are_told_apart():
    assert "在等输入" in act(Shell(("名字:", "bash", True)), "press_key", key="Enter")[1]
    said = act(Shell(("开始", "bash", False)), "wait", seconds=5)[1]
    assert "bash 还在跑" in said and "wait" in said


def test_long_output_keeps_lines_and_can_be_attached_whole():
    rows = [f"第 {i} 行" for i in range(300)]
    _, said, run = act(Shell(("\n".join(["~ % cat a", *rows, "~ %"]), "", False)), "press_key", key="Enter")
    assert all(f"{r}\n" in said for r in rows) and run.found == ["```", *rows, "```"]


def test_a_secret_echoed_back_is_hidden():
    shell = Shell(("~ % echo hunter22\nhunter22\n~ %", "", False))
    said = act(shell, "press_key", {"密码": {"value": "hunter22"}}, key="Enter")[1]
    assert "hunter22" not in said


def test_other_windows_are_left_to_the_usual_way():
    assert not act(SimpleNamespace(), "type", text="你好")[0]
    assert not act(Shell(), "click", target="e1")[0]


def test_the_parts_of_the_app_do_not_share_method_names():
    """MacApp 由好几块（mixin）拼成：两块里同名的方法会悄悄盖掉一个。"""
    from cyber_worker.automation.io.mac_live import MacApp
    owner: dict[str, str] = {}
    clash = []
    for part in MacApp.__bases__:
        for name, value in vars(part).items():
            code = getattr(getattr(value, "__func__", value), "__code__", None)
            if code is not None and not name.startswith("__") and "NotImplementedError" not in code.co_names:  # 只是声明的不算
                if name in owner:
                    clash.append(f"{name}：{owner[name]}、{part.__name__}")
                owner[name] = part.__name__
    assert not clash


def test_one_call_types_runs_and_brings_the_output_back():
    shell = Shell(("~ % ./tick.sh\n第 1 下\n第 2 下", "bash", False))
    said = act(shell, "type", text="./tick.sh", enter=True, watch="第 2 下")[1]
    assert shell.typed == "./tick.sh" and shell.keys == ["Enter"] and "马上回来" in said and "第 1 下" in said


def test_words_at_the_start_of_a_line_come_first():
    text = "070 扳手\n111 灯泡 货号B8070 库存5"
    assert console.place(text, "070") == 0
    assert console.place(text, "库存5") == text.index("库存5") and console.place(text, "没有") == -1


class Roll:
    """假的命令行画面：rows 行，每行 15 点高、颜色各不相同；滚动对齐到整行，画面上下还有标题栏和边。"""

    ROW, VIEW, TOP = 15, 467, 32

    def __init__(self, rows, stuck=False):
        rng = np.random.default_rng(3)
        self.doc = np.repeat(rng.integers(0, 255, (rows, 80, 3), dtype=np.uint8), self.ROW, axis=0)
        self.rows, self.at, self.stuck, self.back = rows, 0, stuck, None

    def geometry(self):
        return SimpleNamespace(x=100, y=50, width=80, height=self.TOP + self.VIEW)

    def console_span(self, start, end):
        return 0.0, float(len(self.doc)), self.rows

    def console_scroll_at(self):
        return 42.0

    def console_scroll(self, offset):
        self.back = offset
        most = max(0, -(-(len(self.doc) + 7 - self.VIEW) // self.ROW))  # 滚到底时最后一行是完整的
        self.at = min(most, round(max(0, offset) / self.ROW)) * self.ROW
        return self.at - 7, (100, 50 + self.TOP, 80, self.VIEW)

    def capture(self):
        shown = np.zeros((self.TOP + self.VIEW, 80, 3), np.uint8)
        part = self.doc[(0 if self.stuck else self.at):][:self.VIEW - 7]
        shown[self.TOP + 7:self.TOP + 7 + len(part)] = part
        return shown


@pytest.fixture
def quick(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(console_shot.time, "monotonic", lambda: now[0])
    return SimpleNamespace(_check=lambda: None, _sleep=lambda s: now.__setitem__(0, now[0] + s))


@pytest.mark.parametrize("rows", [5, 31, 180, 642])
def test_long_capture_has_every_row_once(quick, rows):
    roll = Roll(rows)
    img, note = console_shot.capture(quick, roll, "", "")
    assert np.array_equal(img[:len(roll.doc)], roll.doc) and f"{rows} 行，都在图里" in note
    assert roll.back == 42.0  # 截完滚回原来的地方


def test_long_capture_says_so_when_the_picture_does_not_follow(quick):
    assert console_shot.SHOT_SHORT in console_shot.capture(quick, Roll(180, stuck=True), "", "")[1]


def ask(command, reply, tool="type", unattended=False, ok=(), line="~ %"):
    """执行一条会删东西的命令，用户回 reply：返回 (敲了什么, 按了什么, 问了什么, 告诉模型什么, 记工作流的)。"""
    shell, asked, done = Shell((f"~ % {command}\n~ %", "", False)), [], []
    shell.console_text = lambda: line
    run = SimpleNamespace(found=[], removal_ok=list(ok), unattended=unattended)
    rec = SimpleNamespace(steps=[], mixed=False, before=lambda d: None)
    rt = SimpleNamespace(_begin=lambda *a: SimpleNamespace(), _check=lambda: None, _touch=lambda: None, _typed=lambda *a: None,
                         _fill=lambda text, v: text, _unseal=lambda text, d: (text, text), _w=SimpleNamespace(secrets={}),
                         _wait_answer=lambda run, question, options: asked.append((question, options)) or reply)
    args = {"text": command, "enter": True} if tool == "type" else {"key": "Enter"}
    tools.handled(rt, run, SimpleNamespace(tool=tool, args=args, think=""), shell, {}, done, rec)
    return shell, asked, "".join(done), rec


def test_deleting_asks_first_and_shows_the_command():
    shell, asked, said, rec = ask("rm -rf ~/old", "删除")
    assert "rm -rf ~/old" in asked[0][0] and asked[0][1][0]["danger"] and shell.typed == "rm -rf ~/old" and "执行完了" in said
    assert rec.mixed  # 不存成工作流：回放时没人问


@pytest.mark.parametrize("reply", ["算了", None, "只删里面的日志"])
def test_nothing_is_typed_unless_the_user_says_delete(reply):
    shell, _, said, _ = ask("rm -rf ~/old", reply)
    assert not shell.typed and not shell.keys and "没执行" in said and (reply or "一直没等到") in said


def test_saying_no_lets_the_task_end_normally():
    run = SimpleNamespace(removal_ok=[], unattended=False, turned_down=False)
    assert tools.refused(SimpleNamespace(_wait_answer=lambda *a: "算了"), run, "rm a") and run.turned_down


def test_a_scheduled_job_never_deletes():
    shell, asked, said, _ = ask("rm a", "删除", unattended=True)
    assert not shell.typed and not asked and "没执行" in said


def test_an_old_command_brought_back_with_the_arrow_keys_is_asked_too():
    shell, asked, _, _ = ask("", "算了", tool="press_key", line="me@mac ~ % rm -rf ~/old")
    assert "rm -rf ~/old" in asked[0][0] and shell.keys == ["ctrl+c"]
    shell, asked, _, _ = ask("", "算了", tool="press_key", line="me@mac ~ % rm a", ok=["rm a"])
    assert not asked and shell.keys == ["Enter"]


def test_other_commands_are_not_asked():
    assert not ask("ls -la | grep rm", "算了")[1]


class Chooser(Shell):
    """停在一个菜单上的假程序：方向键能挪。"""

    def __init__(self, ask, options, at=0):
        super().__init__(("选完了", "agent", "screen"))
        self.ask, self.options, self.at = ask, options, at

    def console_menu(self):
        rows = [f"{'❯' if i == self.at else ' '} {i + 1}. {o}" for i, o in enumerate(self.options)]
        return tui.menu("\n".join([self.ask, "", *rows]))

    def press_key(self, key):
        super().press_key(key)
        self.at += {"Down": 1, "Up": -1}.get(key, 0)


def choose(shell, reply="算了", **args):
    asked, done = [], []
    rt = SimpleNamespace(_begin=lambda *a: SimpleNamespace(), _check=lambda: None, _touch=lambda: None, _typed=lambda *a: None,
                         _fill=lambda text, v: text, _unseal=lambda text, d: (text, text), _w=SimpleNamespace(secrets={}),
                         _wait_answer=lambda run, question, options: asked.append(question) or reply)
    run = SimpleNamespace(found=[], removal_ok=[], unattended=False)
    tool = "type" if "text" in args else "press_key"
    tools.handled(rt, run, SimpleNamespace(tool=tool, args=args, think=""), shell, {}, done, None)
    return asked, "".join(done)


@pytest.mark.parametrize("text", ["3", "Rewrite it"])
def test_choosing_moves_there_before_pressing_enter(text):
    shell = Chooser("Which fix?", ["Clamp (Recommended)", "Raise", "Rewrite it"])
    _, said = choose(shell, text=text, enter=True)
    assert shell.keys == ["Down", "Down", "Enter"] and not shell.typed and "选了「Rewrite it」" in said


def test_agreeing_to_a_delete_command_asks_the_user():
    for args in ({"text": "1"}, {"key": "Enter"}):
        shell = Chooser("$ rm a.txt", ["Yes, proceed", "No, tell it what to do"])
        asked, said = choose(shell, **args)
        assert "rm a.txt" in asked[0] and not shell.keys and "没执行" in said
    shell = Chooser("$ rm a.txt", ["Yes, proceed", "No, tell it what to do"])
    assert not choose(shell, text="2")[0] and shell.keys == ["Down", "Enter"]


def test_a_menu_is_handed_over_with_every_option():
    said = tools.choices(tui.menu("Which?\n\n❯ 1. Clamp (Recommended)\n  2. Raise"))
    assert "1 Clamp (Recommended)" in said and "2 Raise" in said and "ask_user" in said


def test_decoration_is_not_a_change_but_a_running_clock_is():
    assert console.words("⠈  * Claude ▗▖") == console.words("Claude  ⠂ ✻")
    assert console.words("Working (1s)") != console.words("Working (2s)")


def test_a_suggestion_in_the_empty_input_is_not_typed_text():
    text = "done\n❯\xa0Fix the other one\n────\n  ? for shortcuts"
    shown = console.without_hint(text, text.index("Fix"))
    assert "Fix the other one" not in shown and console.EMPTY_INPUT in shown
    typed = "❯\xa0hello\n────"
    assert console.without_hint(typed, typed.index("\n")) == typed
    for kept in ("Pick\n❯ 1. Yes\n  2. No", "Trust?\n ❯ No, exit\n   Yes, I trust"):
        assert console.without_hint(kept, kept.index("❯") + 2) == kept
    shell = "me@mac ~ % ls"
    assert console.without_hint(shell, shell.index("ls")) == shell
