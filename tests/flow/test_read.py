"""「读取」步骤：把框出的一块读成一段一段（一行字一段，图片记成占位），runner 把读到的交出去。"""

import random
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from fakes import FakeIO, MemoryAudit

from cyber_worker.flow.runner import Runner, RunStatus
from cyber_worker.flow.schema import Flow
from cyber_worker.flow.screenshot.storage import ScreenshotStorage
from cyber_worker.flow.vision.ocr import Ocr, TextBox
from cyber_worker.flow.vision.read import IMAGE, find_images, read_region

FONTS = ["/System/Library/Fonts/STHeiti Medium.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"]


def blank(w=400, h=300):
    return np.full((h, w, 3), 245, np.uint8)


def noise(w, h, seed=1):
    return np.random.default_rng(seed).integers(0, 256, size=(h, w, 3), dtype=np.uint8)


def test_images_are_big_textured_blocks_without_text():
    img = blank()
    img[20:120, 20:140] = noise(120, 100)  # 一张图片
    img[150:190, 20:60] = noise(40, 40, 2)  # 头像：太小，不算
    img[200:280, 200:380] = noise(180, 80, 3)  # 一个「气泡」：里面大半是字
    text = [(205, 205, 170, 70)]
    found = find_images(img, text, 1.0)
    assert len(found) == 1
    x, y, w, h = found[0]
    assert abs(x - 20) <= 4 and abs(y - 20) <= 4 and abs(w - 120) <= 8 and abs(h - 100) <= 8


def test_same_row_is_left_to_right_despite_jitter():
    """左右两段差一两个像素高：算同一行，按左右排；不会因为抖了一下前后颠倒。"""
    from cyber_worker.flow.vision.read import Block, reading_order

    left, below = Block("text", "左边", 20, 100, 60, 20), Block("text", "下一行", 20, 140, 60, 20)
    a = [Block("text", "右边", 300, 101, 60, 20), left, below]
    b = [Block("text", "右边", 300, 99, 60, 20), left, below]
    assert [x.text for x in reading_order(a)] == [x.text for x in reading_order(b)] == ["左边", "右边", "下一行"]


def test_avatar_read_as_a_character_is_dropped():
    """圆角头像常被认成「0」：一个字、比字行高出一大截的不要；正常的单字（「好」）留着。"""
    def read(crop):
        return [TextBox("0", 10, 10, 40, 40, 0.8), TextBox("张三", 60, 12, 40, 18, 0.99),
                TextBox("好", 60, 40, 16, 18, 0.99), TextBox("明天见", 60, 70, 50, 18, 0.99)]

    blocks = read_region(np.zeros((200, 200, 3), np.uint8), 1.0, (0, 0, 200, 200), read)
    assert [b.text for b in blocks] == ["张三", "好", "明天见"]


def test_region_offsets_and_order():
    """区域里认出的位置换回窗口坐标（点）；Retina 2 倍；从上到下排。"""
    shot = np.full((600, 800, 3), 245, np.uint8)
    shot[260:460, 200:400] = noise(200, 200)  # 区域里的一张图（像素）

    def read(crop):
        assert crop.shape[:2] == (400, 600)  # 区域 (50, 100, 300×200) 点 × 2
        return [TextBox("下面一行", 20, 300, 100, 30, 0.99), TextBox("上面一行", 20, 10, 100, 30, 0.99)]

    blocks = read_region(shot, 2.0, (50, 100, 300, 200), read)
    assert [b.text for b in blocks] == ["上面一行", IMAGE, "下面一行"]
    assert (blocks[0].x, blocks[0].y) == (60, 105)
    img = blocks[1]
    assert img.kind == "image" and abs(img.x - 100) <= 2 and abs(img.y - 130) <= 2


def test_real_chat_screenshot():
    from PIL import Image, ImageDraw, ImageFont

    font = next((f for f in FONTS if Path(f).exists()), None)
    if font is None:
        pytest.skip("没有中文字体")
    img = Image.new("RGB", (420, 360), (244, 245, 247))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(font, 18)
    d.rounded_rectangle((14, 14, 54, 54), 8, fill=(122, 162, 227))  # 头像
    d.text((66, 20), "明早 7 点地铁站集合", font=f, fill=(20, 20, 20))
    shot = np.array(img)[:, :, ::-1].copy()
    shot[80:180, 66:196] = noise(130, 100)  # 一张图片
    img = Image.fromarray(shot[:, :, ::-1].copy())
    d = ImageDraw.Draw(img)
    d.text((66, 220), "大家好，路线有吗？", font=f, fill=(20, 20, 20))
    shot = np.array(img)[:, :, ::-1].copy()
    blocks = read_region(shot, 1.0, (0, 0, 420, 360), Ocr().read)
    texts = [b.text.replace(" ", "") for b in blocks if b.kind == "text" and len(b.text) > 2]  # 空格认得不稳
    assert texts == ["明早7点地铁站集合", "大家好，路线有吗？"]
    assert [b.kind for b in blocks if b.kind == "image"] == ["image"]
    order = [b.kind if b.kind == "image" else b.text for b in blocks if b.kind == "image" or len(b.text) > 2]
    assert order.index("image") == 1  # 图片在两段字中间


class FakeOcr:
    def load(self):
        pass

    def read(self, crop):
        return [TextBox("阿紫：大家好", 10, 10, 120, 20, 0.98)]


def test_runner_hands_over_what_it_read(tmp_path):
    io, audit = FakeIO(lambda: blank()), MemoryAudit()
    runner = Runner(io, ScreenshotStorage(tmp_path / "shots"), audit, rng=random.Random(0), sleep=lambda s: None,
                    now=lambda: datetime(2026, 10, 30, 9, 0), ocr=FakeOcr())
    flow = Flow.model_validate({"name": "读群消息", "window": {"app": "QQ", "width": 400, "height": 300},
                                "steps": [{"id": "s01", "action": "read", "x": 0, "y": 40, "w": 400, "h": 200}]})
    r = runner.run(flow, dry_run=True)  # 读取只看不动，空跑照样读
    assert r.status is RunStatus.OK and len(r.reads) == 1
    read = r.reads[0]
    assert read.step_id == "s01" and read.new_at == "bottom" and [b.text for b in read.blocks] == ["阿紫：大家好"]
    assert read.blocks[0].y == 50  # 区域从 y=40 开始
    assert audit.entries[-1].detail == "读到 1 段字" and audit.entries[-1].screenshot
    assert not [c for c in io.calls if c[0] in ("click", "char")]  # 不碰鼠标键盘
    assert io.calibrations == 0 and ("locate", "QQ") in io.calls  # 只读不动：只找窗口截图，不调到前台、不改大小


def test_flow_with_clicks_is_not_read_only():
    steps = [{"id": "s01", "action": "click", "x": 1, "y": 1}, {"id": "s02", "action": "read", "x": 0, "y": 0, "w": 9, "h": 9}]
    flow = Flow.model_validate({"name": "x", "window": {"app": "QQ", "width": 400, "height": 300}, "steps": steps})
    assert not flow.read_only and flow.model_copy(update={"steps": flow.steps[1:]}).read_only
