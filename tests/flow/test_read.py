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
    assert [b.text for b in blocks] == ["张三\n好\n明天见"]  # 挨得近、左边对齐：合成一段


def test_icons_read_as_a_character_are_dropped_by_where_they_sit():
    """放大镜认成「Q」（把握 0.99）、侧边栏图标「白」「#」：孤零零的单字不要；
    同一行挨着字的（「G 编辑个性签名」）、和上下的字对齐的（成员「a」、右边气泡里的「好」）留着。"""
    def read(crop):
        return [TextBox("群聊成员 683", 10, 10, 90, 17, 0.99), TextBox("Q", 180, 10, 17, 17, 0.99),
                TextBox("白", 300, 10, 20, 20, 0.99), TextBox("#", 300, 40, 20, 20, 0.77),
                TextBox("远程客服", 40, 60, 60, 17, 0.99), TextBox("a", 40, 92, 11, 12, 0.99),
                TextBox("G", 10, 150, 12, 17, 0.99), TextBox("编辑个性签名", 30, 150, 90, 17, 0.99),
                TextBox("明天见见", 200, 200, 70, 17, 0.99), TextBox("好", 254, 240, 16, 17, 0.99)]

    blocks = read_region(np.zeros((400, 400, 3), np.uint8), 1.0, (0, 0, 400, 400), read)
    texts = {t for b in blocks for t in b.text.split("\n")}
    assert not texts & {"Q", "白", "#"}
    assert {"a", "G", "好"} <= texts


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


def three_panels():
    """像 QQ 的三栏：左边会话列表、中间聊天（左边别人的气泡、右边我的气泡）、右边群公告。"""
    from PIL import Image, ImageDraw, ImageFont

    font = next((f for f in FONTS if Path(f).exists()), None)
    if font is None:
        pytest.skip("没有中文字体")
    img = Image.new("RGB", (900, 500), (244, 245, 247))
    d = ImageDraw.Draw(img)
    big, small = ImageFont.truetype(font, 17), ImageFont.truetype(font, 13)
    d.rectangle((0, 0, 259, 500), fill=(230, 232, 236))
    d.rectangle((680, 0, 900, 500), fill=(250, 250, 251))
    d.line((680, 0, 680, 500), fill=(210, 212, 216))
    for i, (name, msg, t) in enumerate([("家人群", "晚饭吃啥", "18:20"), ("工作群", "周报交了吗", "17:02"),
                                        ("同学群", "周末聚餐", "昨天")]):
        y = 20 + i * 70
        d.ellipse((12, y, 44, y + 32), fill=(190, 194, 200))
        d.text((54, y), name, font=big, fill=(30, 30, 30))
        d.text((54, y + 24), msg, font=small, fill=(120, 120, 120))
        d.text((210, y + 2), t, font=small, fill=(150, 150, 150))
    d.text((280, 16), "周末徒步群", font=big, fill=(30, 30, 30))
    y = 60
    for who, lines, me in [("阿紫", ["明早几点出发？"], False), ("小王", ["七点地铁站集合，", "记得带雨衣"], False),
                           (None, ["好的收到"], True)]:
        if who:
            d.text((330, y), who, font=small, fill=(130, 130, 130))
            y += 22
        bw = 20 + 18 * max(len(s) for s in lines)
        x = 650 - bw if me else 330
        d.rounded_rectangle((x, y, x + bw, y + 14 + 24 * len(lines)), 8, fill=(200, 236, 214) if me else (255, 255, 255))
        for k, s in enumerate(lines):
            d.text((x + 10, y + 8 + 24 * k), s, font=big, fill=(20, 20, 20))
        y += 14 + 24 * len(lines) + 26
    d.text((700, 20), "群公告", font=big, fill=(30, 30, 30))
    d.text((700, 50), "周六早上七点出发", font=small, fill=(90, 90, 90))
    return np.array(img)[:, :, ::-1].copy()


def test_panels_are_read_one_after_another_and_lines_make_paragraphs():
    """三栏不交错：一栏读完再读下一栏；人名和他的话、折成两行的话合成一段；左右两边的气泡不拆成两栏。"""
    from cyber_worker.flow.locator.text import volatile
    from cyber_worker.flow.vision.read import separators

    shot = three_panels()
    assert [abs(x - 260) <= 3 or abs(x - 680) <= 3 for x in separators(shot, 1.0)] == [True, True]
    texts = [b.text.replace(" ", "") for b in read_region(shot, 1.0, (0, 0, 900, 500), Ocr().read, skip=volatile)]
    assert texts[:3] == ["家人群\n晚饭吃啥", "工作群\n周报交了吗", "同学群\n周末聚餐"]  # 时间去掉了，名字和预览一段
    chat = texts[3:-1]
    assert chat[0] == "周末徒步群"
    assert chat[1:] == ["阿紫\n明早几点出发？", "小王\n七点地铁站集合，\n记得带雨衣", "好的收到"]
    assert texts[-1] == "群公告\n周六早上七点出发"


def test_suggest_region_takes_the_column_with_most_text():
    from cyber_worker.flow.vision.read import suggest_region

    x, y, w, h = suggest_region(three_panels(), 1.0, Ocr().read)
    assert abs(x - 260) <= 3 and abs(w - 420) <= 6  # 中间聊天那一栏
    assert y <= 16 and y + h >= 230


def test_tight_chat_does_not_become_one_paragraph():
    """消息排得紧：消息和下一个人的名字只隔十来个像素。底色不一样（气泡 / 底板），不合成一段。"""
    from PIL import Image, ImageDraw, ImageFont

    font = next((f for f in FONTS if Path(f).exists()), None)
    if font is None:
        pytest.skip("没有中文字体")
    img = Image.new("RGB", (400, 300), (245, 246, 248))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(font, 15)
    for i, (who, text) in enumerate([("阿紫", "明早几点出发？"), ("小王", "七点地铁站集合"), ("老李", "好的，带上雨衣")]):
        y = 45 + i * 50
        d.text((50, y - 2), who, fill=(120, 120, 120), font=f)
        d.rectangle([50, y + 18, 50 + 18 * len(text), y + 42], fill=(255, 255, 255))
        d.text((56, y + 22), text, fill=(20, 20, 20), font=f)
    shot = np.array(img)[:, :, ::-1].copy()
    texts = [b.text for b in read_region(shot, 1.0, (0, 30, 400, 230), Ocr().read)]
    bubbles = ["明早几点出发？", "七点地铁站集合", "好的，带上雨衣"]
    assert all(sum(m in t for m in bubbles) == 1 for t in texts if any(m in t for m in bubbles))  # 一段里只有一条消息
    assert sum(any(m in t for m in bubbles) for t in texts) == 3


def test_dark_chat_name_and_quoted_reply_stay_one_message():
    """深色主题（真 QQ 的样子）：名字和气泡隔了将近一行、气泡里引用框和正文隔得更远，都还是一条消息；
    浮着的「153条新消息」按钮不是消息。两个人的消息不合在一起。"""
    shot = np.full((340, 470, 3), 31, np.uint8)
    shot[60:95, 60:180] = 52  # ATtacK 的气泡
    shot[145:240, 60:260] = 52  # SIGH 的气泡：上面引用框，下面正文

    def read(crop):
        return [TextBox("153条新消息", 367, 24, 73, 16, 0.99), TextBox("ATtacK", 56, 42, 44, 14, 0.99),
                TextBox("就是大概率降智", 65, 70, 105, 19, 0.99), TextBox("SIGH", 56, 122, 33, 15, 0.99),
                TextBox("@ATtacK 这是啥", 79, 160, 94, 15, 0.99), TextBox("@Nono 日抛的codex号", 67, 210, 149, 17, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 340), read)
    assert [b.text for b in blocks] == ["ATtacK\n就是大概率降智", "SIGH\n@ATtacK 这是啥\n@Nono 日抛的codex号"]
