"""按名字盯：列表里找名字、名字那一行、标题是不是它；执行时读之前按名字点开。"""

import random
from datetime import datetime

from fakes import FakeIO, MemoryAudit
from helpers import screen_with

from cyber_worker.automation.locator.named import find_name, row_of, same_name, title_has, title_strip
from cyber_worker.automation.runner import Runner, RunStatus
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.automation.vision.ocr import TextBox


def test_same_name_only_for_the_same_name():
    assert same_name("家庭群", "家庭群") and same_name("家庭 群", "家庭群")
    assert same_name("周末徒步…", "周末徒步群")  # 显示不全
    assert same_name("家庭群(5)", "家庭群") and same_name("家庭群 · 3 人", "家庭群")  # 后面跟着人数
    assert not same_name("家庭群聊", "家庭群")  # 是另一个群
    assert not same_name("张三丰", "张三") and not same_name("周…", "周末徒步群")  # 不模糊；只剩一个字的不算


def test_row_follows_the_name_wherever_it_moved():
    boxes = [TextBox("工作群", 60, 20, 50, 16, 1), TextBox("家庭群", 60, 70, 50, 16, 1), TextBox("家庭群", 400, 20, 60, 16, 1)]
    box = find_name(boxes, "家庭群")
    assert (box.x, box.y) == (400, 20)  # 好几处：最上面的
    box = find_name(boxes[:2], "家庭群")
    x, y, w, h = row_of(box, cuts=[300.0], width=900)
    assert (x, w) == (0.0, 300.0) and y < 70 and y + h > 70 + 16 * 2  # 一栏宽，包住名字下面那行预览


def test_title_strip_is_right_above_the_area():
    assert title_strip((300, 80, 400, 300)) == (300, 16, 400, 64)
    assert title_strip((300, 5, 400, 300)) is None  # 贴着窗口顶：没有标题那一条
    assert title_has([TextBox("家庭群(12)", 0, 0, 80, 16, 1)], "家庭群")


class ListOcr:
    """标题那一条在点开之前是别的群；点了一下以后就是「家庭群」。整个窗口里能认出列表。"""

    def __init__(self, io):
        self.io = io

    def load(self):
        pass

    def read(self, crop):
        opened = any(c[0] == "click" for c in self.io.calls)
        if crop.shape[0] <= 64:  # 标题那一条
            return [TextBox("家庭群(5)" if opened else "工作群", 10, 10, 80, 16, 1)]
        return [TextBox("工作群", 60, 120, 50, 16, 1), TextBox("家庭群", 60, 170, 50, 16, 1),
                TextBox("阿紫：明早几点出发？", 320, 200, 160, 16, 1)]


def run_read(tmp_path, find):
    io, audit = FakeIO(lambda: screen_with(None, size=(600, 400))), MemoryAudit()
    runner = Runner(io, ScreenshotStorage(tmp_path / "shots"), audit, rng=random.Random(0), sleep=lambda s: None,
                    now=lambda: datetime(2026, 10, 31, 9, 0), ocr=ListOcr(io))
    workflow = Workflow.model_validate({"name": "盯家庭群", "window": {"app": "QQ", "width": 600, "height": 400},
                                        "variables": ["名字"],
                                "steps": [{"id": "s01", "action": "read", "x": 300, "y": 100, "w": 280, "h": 250,
                                           "find": find}]})
    assert not workflow.read_only  # 要点开：会动鼠标
    return runner.run(workflow, variables={"名字": "家庭群"}), io, audit


def test_read_opens_the_name_first(tmp_path):
    r, io, _ = run_read(tmp_path, "{名字}")
    assert r.status is RunStatus.OK and len(r.reads) == 1
    [(_, (x, y), _)] = [c for c in io.calls if c[0] == "click"]  # 点一下就开了，不用双击
    assert abs(x - (100 + 85)) < 3 and abs(y - (50 + 178)) < 3  # 名字的正中间（窗口在 100, 50）


def test_read_stops_when_the_name_is_not_in_the_list(tmp_path):
    r, io, audit = run_read(tmp_path, "周末徒步群")
    assert r.status is RunStatus.ABORTED and "列表里没找到「周末徒步群」" in r.reason
    assert not [c for c in io.calls if c[0] == "click"] and audit.entries[-1].screenshot
