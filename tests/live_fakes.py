"""Shared fakes for the assistant tests (tests/automation/test_live_*.py)."""

from __future__ import annotations

import sys
import threading
import time

import numpy as np

from cyber_worker.automation import live as live_module
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.live import (
    LiveError,
    LiveRunner,
)


class FakeDisplay:
    def __init__(self):
        self.stopped = False

    def start(self):
        return (1920.0, 0.0, 1920.0, 1080.0)

    def frame(self):
        return b"jpeg"

    def stop(self):
        self.stopped = True


class FakeTarget:
    def __init__(self, shown="2", open_error=None, hold=None):
        self.shown, self.open_error, self.hold = shown, open_error, hold
        self.pressed = []
        self.closed = False

    def open(self):
        if self.open_error:
            raise self.open_error

    def move_to(self, x, y):
        return (x, y, 230.0, 400.0)

    def app_name(self):
        return "Calculator"

    def geometry(self):
        return WindowGeometry(2000.0, 100.0, 230.0, 400.0, scale=2.0, handle=7)

    def capture(self):
        return np.zeros((800, 460, 3), np.uint8)

    def locate(self, name):
        return (2010.0, 200.0, 40.0, 40.0)

    def press(self, name):
        if self.hold:
            self.hold.wait(2)
        self.pressed.append(name)

    def press_at(self, x, y):
        self.pressed.append((x, y))

    def type_char(self, ch):
        self.pressed.append(f"字:{ch}")

    def read(self):
        return self.shown, (2010.0, 120.0, 100.0, 30.0)

    def close(self):
        self.closed = True


class FakeLibrary:
    def __init__(self, existing=None):
        self.existing = existing
        self.saved = None
        self.replayed = None
        self.result = ("ok", "")
        self.ops, self.ran, self.run_result, self.back = (), None, ("ok", ""), {}
        self.discarded, self.replays = None, []

    def find(self, name):
        return self.existing

    def save_built(self, name, app, geo, reference, anchor, steps, variables=("算式",), description=""):
        self.saved = (name, app, anchor, [(s.label, s.text, s.crop is not None) for s in steps])
        self.saved_variables, self.saved_key = variables, [s.key for s in steps]
        return "calculator/workflows/x.yaml"

    def operations(self, said=""):
        return list(self.ops)

    def backstage(self, name):
        return self.back.get(name)

    def discard(self, workflow_id):
        self.discarded = workflow_id

    def note_replay(self, workflow_id, ok):
        self.replays.append(ok)

    def run_workflow(self, name, inputs, cancelled, task=""):
        self.ran = (name, inputs)
        return self.run_result

    def labels(self, workflow_id):
        return ["按 AC", "输入 {算式}", "按 ="]

    def replay(self, workflow_id, variables, io, gate, task=""):
        self.replayed = (workflow_id, variables)
        io.move_mouse(2030.0, 220.0)
        io.click("left")
        for ch in variables["算式"]:
            io.type_char(ch)
        io.move_mouse(2060.0, 220.0)
        io.click("left")
        return self.result


def runner(target, library, display=None):
    display = display or FakeDisplay()
    return LiveRunner(lambda: (display, target), library, sleep=lambda s: None), display


def wait_end(r, seconds: float = 3):
    end = time.time() + seconds
    while time.time() < end:
        st = r.state()
        if st and st["status"] != "running":  # 问了用户（waiting）也算走到头了：这一步在等人
            return st
        time.sleep(0.005)
    raise AssertionError("任务没有结束")


def names(st):
    return [s["name"] for s in st["steps"]]


def _typed(st):
    return [s["typed"] for s in st["steps"] if s["typed"]]


# ---------- 模型一步一步操作 ----------
class FakeDriver:
    def __init__(self, page=(("e1", "1"), ("e2", "加"))):
        self.page, self.calls, self.closed, self.fail_on = list(page), [], False, {}
        self.note, self.wrong = "", None

    def open(self, target):
        self.calls.append(("open", target))
        if target == "坏的":
            raise LiveError("打不开")

    def reopen(self, target):
        self.calls.append(("reopen", target))

    def open_copy(self, target):
        self.calls.append(("open_copy", target))

    def borrow(self, target, window=""):
        self.calls.append(("borrow", target, window))
        if not window:
            raise LiveError(f"{target}开着 2 个窗口：「小恐龙」、「邮件」。用 window 写要借的那个标题里的字")

    size = (100.0, 100.0)

    def move_to(self, x, y):
        self.__dict__.setdefault("moves", []).append((x, y))
        return (x, y, *self.size)

    def frame(self):
        return None

    def resize(self, w, h):
        self.size = (w, h)
        return (0.0, 0.0, w, h)

    def elements(self):
        return list(self.page)

    def screen_note(self):
        return self.note

    def find(self, text):
        self.calls.append(("find", text))
        return sum(text in t for _, t in self.page)

    def read_back(self, text):
        return self.wrong

    def rect(self, ref):
        return (2000.0, 100.0, 20.0, 20.0)

    def click(self, ref):
        self.calls.append(("click", ref))
        if ref in self.fail_on:
            raise LiveError(self.fail_on[ref])
        self.page.append((f"r{len(self.page)}", "变了"))

    def type_char(self, ch):
        self.calls.append(("type", ch))

    def press_key(self, key):
        self.calls.append(("key", key))

    def tap(self, key):
        self.calls.append(("tap", key))

    def scroll(self, direction, amount=5, ref=None):
        self.calls.append(("scroll", direction, amount, ref))
        self.page.append(("s", "滚了"))

    def click_with(self, ref, button, count, hold, modifiers):
        self.calls.append(("click_with", ref, button, count, hold, modifiers))
        self.page.append((f"c{len(self.page)}", "点了"))

    def hover(self, ref):
        self.calls.append(("hover", ref))
        self.page.append(("h", "提示"))

    def drag(self, ref, to):
        self.calls.append(("drag", ref, to))
        self.page.append(("g", "拖了"))

    def app_name(self):
        return "测试程序"

    def geometry(self):
        return WindowGeometry(2000.0, 100.0, 100.0, 100.0, scale=1.0, handle=7)

    def capture(self):
        return np.zeros((100, 100, 3), np.uint8)

    def press_at(self, x, y):
        self.calls.append(("press_at", x, y))

    def close(self):
        self.closed = True

    def drop_strays(self, keep_borrowed=False):
        self.strays_dropped = getattr(self, "strays_dropped", 0) + 1


class D:
    def __init__(self, tool, reply="", **args):
        self.tool, self.args, self.think, self.reply = tool, args, "想了一下", reply
        self.refine = None


def agent_runner(answers, driver=None, library=None):
    driver = driver or FakeDriver()
    display = FakeDisplay()
    asked = []
    queue = list(answers)

    def plan(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note="",
             viewed=(), groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=(), goal="", parts=(),
             parts_quiet=0,
             tried=(), zooms=None, draft=""):
        asked.append({"building": building, "done": done, "screen": screen, "operations": operations, "history": history,
                      "steers": steers, "persona": persona, "note": note, "thoughts": thoughts, "new_words": new_words,
                      "jobs": jobs, "notices": notices, "tried": tried, "zooms": zooms, "draft": draft})
        item = queue.pop(0) if queue else D("finish", result="完")
        if isinstance(item, BaseException):  # 这一问模型出了状况（连不上、正忙）
            raise item
        return item

    r = LiveRunner(lambda: (display, FakeTarget()), library or FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, driver), plan=plan)
    return r, driver, display, asked


def _scripted(answers):
    left = list(answers)
    return lambda *a, **k: left.pop(0) if left else D("finish", result="完")


def tidied_runner(lib, keep, driver=None):
    driver = driver or FakeDriver()
    answers = [D("create_workflow", name="写", app="记事本", inputs={}), D("click", target="e1"), D("click", target="e2"),
               D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r._tidy = keep
    return r


# ---------- 动手前核对、不重复 ----------
def _built(*steps):
    return [D("create_workflow", name="试试"), D("open", target="程序"), *steps]


def slow_game(tmp_path, monkeypatch, pause):
    fake = tmp_path / "slow_game.py"  # 假的游戏智能体：每局之间停一会儿，好在玩的时候插话 / 叫停
    fake.write_text("import json, sys, time\n"
                    f"for i, s in ((1, 7), (2, 12)):\n    time.sleep({pause})\n"
                    "    print('@cw ' + json.dumps({'round': i, 'score': s}), flush=True)\n")
    monkeypatch.setattr(sys.modules[live_module.GameTools.__module__], "GAME_CMD", [str(fake)])
    driver = FakeDriver()
    driver.pid = lambda: 4242
    return driver


def _parallel_runner(route):
    """w1 一直在玩（卡在 gate 上、手上有后台任务），别的帮手照常做完。"""

    from cyber_worker.engine.coordinator import Route
    gate = threading.Event()
    driver = FakeDriver()
    display = FakeDisplay()
    asked = {}

    def plan(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note="",
             viewed=(), groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=(), goal="", parts=(),
             parts_quiet=0,
             zooms=None, draft=""):
        asked.setdefault(task, []).append({"done": done, "new_words": new_words})
        if task.startswith("一直玩"):
            gate.wait(3)
            return D("finish", result="玩完了")
        if "计算器" in task and len(asked[task]) == 1:
            return D("open", target="计算器")
        return D("finish", result=f"{task}：好了")

    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, driver), plan=plan, route=lambda w, roster, h: route(w, roster, Route),
                   icons={"desktop": "🖥️", "game": "🎮"})
    r._jobs_of = lambda w: ["game1"] if w.run.text.startswith("一直玩") else []
    return r, gate, asked


def _until(cond):
    end = time.time() + 3
    while time.time() < end:
        if cond():
            return
        time.sleep(0.005)
    raise AssertionError("等不到")


def _video_runner(route=None):
    """视频的活一件一件卡在各自的 gate 上，放行了才做完；记下按什么顺序开始做的。"""

    gates, began = {}, []
    display = FakeDisplay()

    def plan(task, building, variables, done, *a, **k):
        if not done:
            began.append(task)
        gates.setdefault(task, threading.Event()).wait(3)
        return D("finish", result=f"{task}：好了")

    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=plan,
                   route=route or _video_route, icons={"desktop": "🖥️", "video": "🎬"})
    return r, gates, began


def _video_route(words, roster, history):
    """带话的视频活由总管看意图（这里总说是另一个视频的活）；只发链接的不该问它。"""
    from cyber_worker.engine.coordinator import Route
    assert not words.startswith("http"), "只发链接的视频活不该交给总管"
    return Route("dispatch", kind="video", short="视频")


def _release(gates, task):
    gates.setdefault(task, threading.Event()).set()


class _Settings:
    """软件操作的假清单：改音效成功，改不存在的项失败。"""

    def run(self, name, args, said=""):
        if args.get("key") != "play_sounds":
            raise ValueError("没有这一项")
        return {"say": "操作音效 开 → 关", "card": {"kind": "settings", "id": "c1", "rows": [], "undo": True}}

    def query(self, what, name=""):
        return ""


class G(D):
    """带卡片字段的决定：goal / parts / part_done。"""

    def __init__(self, tool, goal="", parts=(), parts_quiet=0, part_done=(), strategy="", **args):
        super().__init__(tool, **args)
        self.goal, self.parts, self.strategy = goal, tuple(parts), strategy
        self.part_done = (part_done,) if isinstance(part_done, int) else tuple(part_done)


def _slider_world():
    """滑块世界：拼图块（实心、跟着把手横着走）在 x=40，同一行 400 处是真缺口；按住挪时画面上那块整块跟着动。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    def draw(piece_x):
        img = np.full((400, 600, 3), 200, np.uint8)
        cv2.rectangle(img, (400, 100), (450, 150), (30, 30, 30), 2)
        cv2.circle(img, (450, 125), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (240, 120, 40), -1)
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (piece_x + 50, 125), 8, (30, 30, 30), 2)
        return img
    state, events = {"x": 40}, []

    def mouse(kind, x, y):
        events.append((kind, round(x), round(y)))
        if kind == "drag":
            state["x"] = 40 + round(x - events[0][1])
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: draw(state["x"]), elements=lambda: [("e1", "验证")], mouse_event=mouse,
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [(32.0, 88.0, 50 + 24 + 24.0, 74.0), (30.0, 340.0, 60.0, 40.0)])
    return driver, events


ON_PIECE = (30 / 600, 90 / 400, 100 / 600, 160 / 400)   # 「目标」框在了要挪的那块自己身上


REAL_GAP = (390 / 600, 90 / 400, 470 / 600, 160 / 400)


class _Chat:
    """假的聊天窗口：新的在下面，一开始在最下面；翻到最上面先显示「正在加载…」，下一次读画面时才加载出更早的一批。"""

    def __init__(self, lines, batch=12, view=8):
        self.all, self.batch, self.view = lines, batch, view
        self.shown = max(0, len(lines) - batch)
        self.top = len(lines) - self.shown - view  # 在已加载的里面，画面从第几条开始
        self.loading = False

    def _loaded(self):
        return self.all[self.shown:]

    def elements(self):
        if self.loading:  # 读一次画面的工夫，更早的那批就加载好了（画面停在原来那条上）
            more = min(self.batch, self.shown)
            self.shown -= more
            self.top += more
            self.loading = False
            return [("e0", "正在加载…")] + [(f"m{i}", t) for i, t in enumerate(self._loaded()[self.top:self.top + self.view])]
        head = [("e0", "没有更早的消息了" if self.shown == 0 else "上滑加载更早的消息")] if self.top == 0 else []
        return head + [(f"m{self.shown + self.top + i}", t) for i, t in enumerate(self._loaded()[self.top:self.top + self.view])]

    def scroll(self, direction, amount, ref=None):
        n = len(self._loaded())
        self.top = max(0, self.top - amount) if direction == "up" else min(max(0, n - self.view), self.top + amount)
        if self.top == 0 and self.shown > 0:
            self.loading = True

    def groups(self):
        return {}


def _chat_lines():
    return (["前天"] + [f"妈妈 08:{i:02d} 好的" for i in range(10)] + ["昨天"] + [f"爸爸 09:{i:02d} 收到" for i in range(13)]
            + ["我 23:00 好的", "今天"] + [f"姐姐 10:{i:02d} 吃饭" for i in range(9)])


class _Canvas(FakeDriver):
    """按住拖就在画布上留下笔迹（ink=False：按住拖什么都不出）。"""

    def __init__(self, ink=True, clears=False):
        super().__init__()
        self.ink, self.img, self.events, self.pen = ink, np.full((100, 100, 3), 255, np.uint8), [], None
        self.clears = clears  # 一松手就判、清掉笔迹（答题页判错后换新题）

    def frame(self):
        return (2000.0, 100.0, 100.0, 100.0)

    def mouse_event(self, kind, x, y, button="left"):
        import cv2
        self.events.append(kind)
        p = (round(x - 2000), round(y - 100))
        if kind == "drag" and self.pen and self.ink:
            cv2.line(self.img, self.pen, p, (0, 0, 0), 2)
        self.pen = None if kind == "up" else p
        if kind == "up" and self.clears:
            self.img[:] = 255

    def capture(self):
        return self.img.copy()
