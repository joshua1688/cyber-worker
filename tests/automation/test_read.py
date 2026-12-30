"""「读取」步骤：把框出的一块读成一段一段（一行字一段，图片记成占位），runner 把读到的交出去。"""

import random
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest
from fakes import FakeIO, MemoryAudit

from cyber_worker.automation.runner import Runner, RunStatus
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.automation.vision.ocr import Ocr, TextBox
from cyber_worker.automation.vision.read import IMAGE, Block, find_images, messages, read_region

FONTS = ["/System/Library/Fonts/STHeiti Medium.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"]


def said(b) -> str:
    """一条读到的东西写成「谁\n说了什么」，方便对照；没有人的（群公告）只有字。"""
    return f"{b.who}\n{b.text}" if b.who else b.text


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
    from cyber_worker.automation.vision.read import Block, reading_order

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

    from cyber_worker.automation.vision.read import lone_icon

    boxes = read(None)
    icons = {b.text for b in boxes if lone_icon(b, boxes, 17)}
    assert icons == {"Q", "白", "#"}  # 「a」「G」「好」是字：放进某个人的消息里（「张三 / 好」）
    blocks = read_region(np.zeros((400, 400, 3), np.uint8), 1.0, (0, 0, 400, 400), read)
    assert all(len(b.text.strip()) > 1 for b in blocks)  # 单独一个字不成段


def test_region_offsets_and_order():
    """区域里认出的位置换回窗口坐标（点）；Retina 2 倍；从上到下排。"""
    shot = np.full((600, 800, 3), 245, np.uint8)
    shot[260:460, 200:400] = noise(200, 200)  # 区域里的一张图（像素）

    def read(crop):
        assert crop.shape[:2] == (400, 600)  # 区域 (50, 100, 300×200) 点 × 2
        return [TextBox("下面一行", 20, 300, 100, 30, 0.99), TextBox("上面一行", 20, 10, 100, 30, 0.99)]

    blocks = read_region(shot, 2.0, (50, 100, 300, 200), read)
    assert [b.text for b in blocks] == ["上面一行", "下面一行"]  # 没人发、没有字的图片不算一段
    assert (blocks[0].x, blocks[0].y) == (60, 105)
    (x, y, _w, _h), = find_images(shot[200:600, 100:700], [], 2.0)  # 区域里的图片，像素
    assert abs((100 + x) / 2 - 100) <= 2 and abs((200 + y) / 2 - 130) <= 2


def test_real_chat_screenshot():
    from PIL import Image, ImageDraw, ImageFont

    font = next((f for f in FONTS if Path(f).exists()), None)
    if font is None:
        pytest.skip("没有中文字体")
    img = Image.new("RGB", (420, 360), (244, 245, 247))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(font, 18)
    d.rounded_rectangle((14, 14, 54, 54), 8, fill=(122, 162, 227))  # 头像
    d.text((66, 12), "阿紫", font=ImageFont.truetype(font, 13), fill=(130, 130, 130))  # 名字
    d.text((66, 36), "明早 7 点地铁站集合", font=f, fill=(20, 20, 20))
    shot = np.array(img)[:, :, ::-1].copy()
    shot[80:180, 66:196] = noise(130, 100)  # 一张图片
    img = Image.fromarray(shot[:, :, ::-1].copy())
    d = ImageDraw.Draw(img)
    d.text((66, 196), "大家好，路线有吗？", font=f, fill=(20, 20, 20))
    shot = np.array(img)[:, :, ::-1].copy()
    blocks = read_region(shot, 1.0, (0, 0, 420, 360), Ocr().read)
    # 只有一个头像：后面的字、图都是阿紫说的；按顺序读出来，图片在两段字中间
    assert [b.who for b in blocks] == ["阿紫"]
    lines = [t.replace(" ", "") for t in blocks[0].text.split("\n")]  # 空格认得不稳
    assert lines == ["明早7点地铁站集合", IMAGE, "大家好，路线有吗？"]


class FakeOcr:
    def load(self):
        pass

    def read(self, crop):
        return [TextBox("阿紫：大家好", 10, 10, 120, 20, 0.98)]


def test_runner_hands_over_what_it_read(tmp_path):
    io, audit = FakeIO(lambda: blank()), MemoryAudit()
    runner = Runner(io, ScreenshotStorage(tmp_path / "shots"), audit, rng=random.Random(0), sleep=lambda s: None,
                    now=lambda: datetime(2026, 10, 30, 9, 0), ocr=FakeOcr())
    workflow = Workflow.model_validate({"name": "读群消息", "window": {"app": "QQ", "width": 400, "height": 300},
                                "steps": [{"id": "s01", "action": "read", "x": 0, "y": 40, "w": 400, "h": 200}]})
    r = runner.run(workflow, dry_run=True)  # 读取只看不动，空跑照样读
    assert r.status is RunStatus.OK and len(r.reads) == 1
    read = r.reads[0]
    assert read.step_id == "s01" and [(b.who, b.text) for b in read.blocks] == [("阿紫", "大家好")]
    assert read.blocks[0].y == 50  # 区域从 y=40 开始
    assert audit.entries[-1].detail == "读到 1 条消息" and audit.entries[-1].screenshot  # 「阿紫：大家好」是阿紫说的
    assert not [c for c in io.calls if c[0] in ("click", "char")]  # 不碰鼠标键盘
    assert io.calibrations == 0 and ("locate", "QQ") in io.calls  # 只读不动：只找窗口截图，不调到前台、不改大小


def test_workflow_with_clicks_is_not_read_only():
    steps = [{"id": "s01", "action": "click", "x": 1, "y": 1}, {"id": "s02", "action": "read", "x": 0, "y": 0, "w": 9, "h": 9}]
    workflow = Workflow.model_validate({"name": "x", "window": {"app": "QQ", "width": 400, "height": 300}, "steps": steps})
    assert not workflow.read_only and workflow.model_copy(update={"steps": workflow.steps[1:]}).read_only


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
    from cyber_worker.automation.locator.text import volatile
    from cyber_worker.automation.vision.panes import separators

    shot = three_panels()
    assert [abs(x - 260) <= 3 or abs(x - 680) <= 3 for x in separators(shot, 1.0)] == [True, True]
    # 区域里有头像（左边的会话列表）：只要「谁 + 说了什么」，聊天栏、群公告里没有头像的字都不要
    texts = [said(b).replace(" ", "") for b in read_region(shot, 1.0, (0, 0, 900, 500), Ocr().read, skip=volatile)]
    assert texts == ["家人群\n晚饭吃啥", "工作群\n周报交了吗", "同学群\n周末聚餐"]  # 时间去掉了
    # 只框没有头像的聊天栏 + 群公告：照常按位置合段，一栏读完再读下一栏
    texts = [said(b).replace(" ", "") for b in read_region(shot, 1.0, (262, 0, 638, 500), Ocr().read, skip=volatile)]
    chat = texts[:-1]
    assert chat[0] == "周末徒步群"
    assert chat[1:] == ["阿紫\n明早几点出发？", "小王\n七点地铁站集合，\n记得带雨衣", "好的收到"]
    assert texts[-1] == "群公告\n周六早上七点出发"


def test_suggest_region_takes_the_column_with_most_text():
    from cyber_worker.automation.vision.read import suggest_region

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


def test_words_in_a_picture_follow_it_and_the_new_messages_arrow_is_dropped():
    """真 QQ（深色）：表情包上印着的「哈哈哈哈哈」跟在「[图片]」后面，人名下面的图片和名字是一段；
    「378条新消息」按钮前面的箭头图标认成了「人」：按钮去掉了，箭头也不要。"""
    shot = np.full((300, 470, 3), 31, np.uint8)
    shot[60:216, 60:216] = noise(156, 156)  # 偽物发的表情包
    shot[235:260, 60:190] = 52  # 龙卷风的气泡

    def read(crop):
        return [TextBox("人", 351, 6, 11, 13, 0.55), TextBox("378条新消息", 365, 7, 74, 16, 0.99),
                TextBox("偽物", 60, 42, 30, 18, 0.89), TextBox("哈哈哈哈哈", 96, 189, 72, 17, 0.99),
                TextBox("龙卷风", 60, 215, 41, 17, 0.99), TextBox("我得去看最新一集", 70, 238, 119, 19, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 300), read)
    assert [b.text for b in blocks] == ["偽物\n[图片] 哈哈哈哈哈", "龙卷风\n我得去看最新一集"]


def chat_with_avatars(dark: bool):
    """聊天画面：每条消息一个头像。深色像 QQ（左边头像旁边有名字），浅色像微信私聊（没有名字、自己在右边、绿气泡）。"""
    from PIL import Image, ImageDraw, ImageFont

    font = next((f for f in FONTS if Path(f).exists()), None)
    if font is None:
        pytest.skip("没有中文字体")
    panel, bubble, mine = ((31, 31, 31), (52, 52, 52), (0, 102, 204)) if dark else ((237, 237, 237), (255, 255, 255),
                                                                                   (149, 236, 105))
    ink, name_ink = ((230, 230, 230), (150, 150, 150)) if dark else ((20, 20, 20), (130, 130, 130))
    img = Image.new("RGB", (480, 420), panel)
    d = ImageDraw.Draw(img)
    f, small = ImageFont.truetype(font, 15), ImageFont.truetype(font, 12)
    y = 20
    talk = [("阿紫", ["明早几点出发？"], False, False), ("小王", ["七点地铁站集合，", "记得带雨衣"], False, False),
            (None, ["好的收到"], True, False), ("阿紫", [], False, True)]
    for who, lines, me, pic in talk:
        ax = 430 if me else 14
        d.rounded_rectangle((ax, y, ax + 36, y + 36), 6, fill=(120, 160, 220) if not me else (220, 150, 120))
        d.ellipse((ax + 10, y + 8, ax + 26, y + 24), fill=(250, 250, 250))
        top = y
        if who and dark:
            d.text((60, y - 2), who, font=small, fill=name_ink)
            top = y + 18
        if pic:
            shot = np.array(img)
            shot[top:top + 110, 60:200] = noise(140, 110)[:, :, ::-1]
            img = Image.fromarray(shot)
            d = ImageDraw.Draw(img)
            d.rectangle((90, top + 80, 170, top + 100), fill=(250, 250, 250))
            d.text((96, top + 82), "哈哈哈哈", font=f, fill=(20, 20, 20))
            y = top + 130
            continue
        bw = 20 + 16 * max(len(s) for s in lines)
        x = ax - 10 - bw if me else 60
        d.rounded_rectangle((x, top, x + bw, top + 14 + 22 * len(lines)), 6, fill=mine if me else bubble)
        for k, s in enumerate(lines):
            d.text((x + 10, top + 7 + 22 * k), s, font=f, fill=ink)
        y = top + 14 + 22 * len(lines) + 22
    return np.array(img)[:, :, ::-1].copy()


@pytest.mark.parametrize("dark", [True, False])
def test_chat_is_split_by_avatar(dark):
    """以头像为准：一个头像一条消息，名字、几行字、图片（连同图片上的字）都归它；每条都有名字：
    右边的头像是自己「我」，左边旁边没写名字的（微信私聊）是「对方」。深色带名字（QQ）、浅色不带名字都一样读。"""
    blocks = read_region(chat_with_avatars(dark), 1.0, (0, 0, 480, 420), Ocr().read)
    texts = [said(b).replace(" ", "") for b in blocks]
    names = ["阿紫\n", "小王\n", "", "阿紫\n"] if dark else ["对方\n", "对方\n", "", "对方\n"]  # 每条都有名字
    assert texts == [f"{names[0]}明早几点出发？", f"{names[1]}七点地铁站集合，\n记得带雨衣", "我\n好的收到",
                     f"{names[3]}[图片]哈哈哈哈"]


def test_list_rows_are_split_by_avatar_and_badges_stay_with_their_row():
    """会话列表、群成员：一行一个头像；下面的预览归这一行；未读数的小圆块不是「自己的头像」。"""
    from cyber_worker.automation.vision.read import Block, avatar_column, messages

    faces = [Block("image", "", 10, y, 36, 36) for y in (10, 60, 110)] + [Block("image", "", 200, 70, 20, 18)]
    words = [Block("text", "家庭群", 56, 10, 50, 16), Block("text", "张三：晚饭吃啥", 56, 30, 100, 14),
             Block("text", "周末徒步群", 56, 60, 70, 16), Block("text", "管理员", 140, 60, 40, 16),
             Block("text", "阿紫", 56, 110, 30, 16)]
    avatars = avatar_column(faces, words, 0, 240, 16)
    assert [s for _, s in avatars] == ["left"] * 3
    got, loose = messages(words, avatars, 16)
    # 「管理员」和名字同一行，是头衔；「周末徒步群」「阿紫」只有名字、没有内容：不成一条
    assert [(b.who, b.text) for b in got] == [("家庭群", "张三：晚饭吃啥")] and not loose


def test_one_character_name_beside_an_avatar_is_kept():
    """名字只有一个字（「∞」）：在头像旁边、和头像顶部齐平，是名字，不当成图标去掉；别处的单字图标照样去掉。"""
    shot = np.full((300, 470, 3), 31, np.uint8)
    shot[20:56, 14:50] = noise(36, 36, 4)  # 头像
    shot[44:200, 60:260] = noise(200, 156)  # 他发的图片

    def read(crop):
        return [TextBox("∞", 60, 22, 14, 14, 0.9), TextBox("人", 351, 6, 11, 13, 0.55)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 300), read)
    assert [said(b) for b in blocks] == ["∞\n[图片]"]


def test_digit_name_beside_an_avatar_is_not_dropped_as_a_time():
    """「∞」被认成「80」：纯数字平时当会变的计数去掉，在头像旁边名字的位置上就是名字；别处的「16:32」照样去掉。"""
    from cyber_worker.automation.locator.text import volatile

    shot = np.full((300, 470, 3), 31, np.uint8)
    shot[60:96, 14:50] = noise(36, 36, 4)
    shot[84:140, 60:200] = 52

    def read(crop):
        return [TextBox("16:32", 200, 20, 36, 16, 0.99), TextBox("80", 60, 62, 12, 10, 0.81),
                TextBox("一千公里", 70, 100, 61, 20, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 300), read, skip=volatile)
    assert [said(b) for b in blocks] == ["80\n一千公里"]


def test_floating_new_messages_button_is_not_a_message():
    """「↓87」按钮：箭头认成「V」、87 是会变的计数。不归任何头像，也不挨着真正的字：不是消息。"""
    from cyber_worker.automation.locator.text import volatile

    shot = np.full((300, 470, 3), 31, np.uint8)
    shot[20:56, 14:50] = noise(36, 36, 4)
    shot[44:80, 60:200] = 52

    def read(crop):
        return [TextBox("龙卷风", 60, 22, 41, 16, 0.99), TextBox("一千公里", 70, 52, 61, 20, 0.99),
                TextBox("V", 380, 250, 12, 12, 0.6), TextBox("87", 396, 249, 18, 14, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 300), read, skip=volatile)
    assert [said(b) for b in blocks] == ["龙卷风\n一千公里"]


def test_no_paragraph_is_a_single_character():
    """按结构读：每段是「名字 + 内容」或一整句话。孤零零一个字的段（引用框角上的图标认成「不」）不要。"""
    def read(crop):
        return [TextBox("张三撤回了一条消息", 120, 20, 140, 16, 0.99), TextBox("不", 300, 200, 14, 14, 0.9)]

    blocks = read_region(np.full((300, 470, 3), 31, np.uint8), 1.0, (0, 0, 470, 300), read)
    assert [b.text for b in blocks] == ["张三撤回了一条消息"]


def test_title_badge_before_the_name_is_not_the_name():
    """QQ 群里「[管理员] 张三」：头衔是带底色的小标签，排在名字前面、离头像最近。名字是写在底上的那段字，
    头衔不算名字也不算内容。"""
    shot = np.full((200, 470, 3), 31, np.uint8)
    shot[20:56, 14:50] = noise(36, 36, 4)  # 头像
    shot[22:38, 58:96] = (200, 120, 40)  # 蓝底的「管理员」标签
    shot[46:76, 60:220] = 52  # 气泡

    def read(crop):
        return [TextBox("管理员", 59, 23, 36, 14, 0.99), TextBox("张三", 100, 22, 30, 14, 0.99),
                TextBox("不知道是手机号问题", 68, 52, 131, 17, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 200), read)
    assert [(b.who, b.text) for b in blocks] == [("张三", "不知道是手机号问题")]


def test_title_pill_read_together_with_the_name_is_cut_off():
    """「LV6 青铜」等级标签和名字被认成一块：开头那段带底色的是头衔，去掉，后面单独认成名字。"""
    shot = np.full((200, 470, 3), 31, np.uint8)
    shot[20:56, 14:50] = noise(36, 36, 4)
    shot[22:38, 58:106] = 52  # 暗灰底的等级标签
    shot[22:38, 120:200:6] = 200  # 名字的笔画（一竖一竖，中间有空）
    shot[46:76, 60:220] = 52

    def read(crop):
        return [TextBox("LV6青铜张三", 58, 22, 142, 16, 0.99), TextBox("签到", 68, 52, 40, 17, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 200), read, read_line=lambda img: "张三")
    assert [(b.who, b.text) for b in blocks] == [("张三", "签到")]


def test_moments_post_avatar_name_text_and_photo_grid():
    """朋友圈（高分辨率截图）：左边头像、右边名字，名字下面是正文和九宫格。头像有九十多像素，也够图片的大小；
    九宫格的照片也是一列列一样大的方块，但左右挨着一样大的方块，不是头像。"""
    shot = np.full((560, 740, 3), 255, np.uint8)
    shot[37:126, 26:115] = noise(89, 89, 5)  # 头像
    for i, x in enumerate((132, 317, 502)):
        shot[153:323, x:x + 170] = noise(170, 170, 10 + i)  # 一排照片，中间隔着白缝

    def read(crop):
        return [TextBox("香菜", 128, 36, 79, 46, 0.99), TextBox("朋友圈终于可以发实况啦", 129, 89, 388, 46, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 740, 560), read)
    assert [(b.who, b.text) for b in blocks] == [("香菜", "朋友圈终于可以发实况啦\n[图片]\n[图片]\n[图片]")]


def test_comment_line_name_colon_text_is_who_said_what():
    """朋友圈评论区没有头像，一行写成「郭静: 确实是这样」：也是谁说了什么。「5:48 PM」是时间，不是「5」说的。"""
    def read(crop):
        return [TextBox("郭静: 确实是这样", 100, 40, 160, 18, 0.99), TextBox("5:48 PM", 100, 120, 60, 14, 0.99)]

    blocks = read_region(np.full((200, 400, 3), 245, np.uint8), 1.0, (0, 0, 400, 200), read)
    assert [(b.who, b.text) for b in blocks] == [("郭静", "确实是这样")]


def test_light_bubble_level_with_the_avatar_is_content_not_a_name():
    """浅色主题（B站私信）：白气泡在浅灰底上只差十来个色阶，气泡第一行和头像顶齐平。那是内容，不是名字：
    私信里不写名字，就是「对方」。贴着截图右边、被切掉一截的头像是自己。"""
    shot = np.full((300, 460, 3), 244, np.uint8)
    shot[20:56, 10:46] = noise(36, 36, 6)  # 对方的头像
    shot[20:60, 60:300] = 255  # 白气泡
    shot[120:156, 440:460] = noise(20, 36, 7)  # 自己的头像：贴着右边，被切掉一截
    shot[120:150, 250:430] = 255

    def read(crop):
        return [TextBox("今年只是半导体原料", 72, 30, 150, 18, 0.99), TextBox("还是帅的", 350, 126, 70, 18, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 460, 300), read)
    assert [(b.who, b.text) for b in blocks] == [("对方", "今年只是半导体原料"), ("我", "还是帅的")]


def test_sticker_only_message_and_time_after_the_name():
    """只发了一个小表情：不够图片大、也没有字，名字下面有个气泡，记成「[表情]」。
    名字后面跟着发送时间（「李四 10-31 18:14:24」）：时间不是名字。"""
    shot = np.full((300, 470, 3), 31, np.uint8)
    shot[20:52, 14:46] = noise(32, 32, 4)
    shot[44:84, 54:94] = 52  # 只装着一个表情的气泡
    shot[54:74, 64:84] = noise(20, 20, 8)
    shot[140:172, 14:46] = noise(32, 32, 9)
    shot[164:194, 54:200] = 52

    def read(crop):
        return [TextBox("王五", 54, 20, 30, 16, 0.99), TextBox("李四 10-31 18:14:24", 54, 140, 140, 16, 0.99),
                TextBox("好的", 64, 170, 30, 16, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 300), read)
    assert [(b.who, b.text) for b in blocks] == [("王五", "[表情]"), ("李四", "好的")]


@pytest.mark.parametrize("tall, want", [(20.0, "[表情]"), (60.0, "[表情]"), (200.0, "[图片]")])
def test_unread_thing_under_a_name_is_a_sticker_or_picture_by_size(tall, want):
    """名字下面画着东西、却没认出字也没认出图片：按大小分（用户的规则）。很小是「[表情]」；
    大张的是「[图片]」（拍的文档：照片里印满了字，字盖住大半，被当成气泡不算图片，以前一律记成表情）。"""
    lh = 16.0
    avatar = Block("image", "", 14, 20, 32, 32)
    name = Block("text", "望", 54, 20, 16, 16)
    said, _ = messages([name], [(avatar, "left")], lh, drawn=lambda a, side, top, bottom: tall)
    assert [(b.who, b.text) for b in said] == [("望", want)]


def test_a_post_keeps_where_its_photos_are():
    """动态：名字、正文、正下方的两张配图归这一条，配图的框也跟着这一条（读长内容时能切下来给用户看）。"""
    lh = 16.0
    avatar = Block("image", "", 14, 20, 32, 32)
    name = Block("text", "张三", 54, 20, 30, 16)
    text = Block("text", "今天去爬山", 54, 44, 80, 16)
    photos = [Block("image", "[图片]", 54, 70, 90, 90), Block("image", "[图片]", 150, 70, 90, 90)]
    said, _ = messages([name, text, *photos], [(avatar, "left")], lh)
    assert [(b.who, b.pics) for b in said] == [("张三", ((54, 70, 90, 90), (150, 70, 90, 90)))]
    timed, _ = messages([name, text, *photos, Block("text", "2小时前", 54, 166, 50, 14)], [(avatar, "left")], lh)
    assert timed[0].when == "2小时前" and "2小时前" not in timed[0].text  # 时间不算内容，但要留着：读到哪停靠它


def test_name_row_with_only_a_title_uses_the_title():
    """空白昵称：名字栏里只有一个「LV32」等级标签。标签是满底色、和字一样高的小块（气泡比字高一圈）；
    没有别的名字时拿它当名字，同一个人每次都一样。"""
    shot = np.full((200, 470, 3), 31, np.uint8)
    shot[20:52, 14:46] = noise(32, 32, 4)
    shot[20:35, 54:86] = 46  # 「LV32」标签：只比底板亮一点、和字一样高
    shot[44:80, 54:200] = 52  # 气泡

    def read(crop):
        return [TextBox("LV32", 55, 20, 30, 15, 0.99), TextBox("画面很清晰", 64, 52, 80, 16, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 470, 200), read)
    assert [(b.who, b.text) for b in blocks] == [("LV32", "画面很清晰")]


def test_feed_post_text_and_photos_sit_below_the_avatar():
    """动态、评论的版式：名字在头像右边，正文和图片在头像正下方、左边和头像对齐，到下一个头像为止都是这一条。
    底下的时间、点赞数是会变的数字，不要。"""
    shot = np.full((520, 680, 3), 24, np.uint8)
    for top in (10, 270):
        shot[top:top + 40, 13:53] = noise(40, 40, top)  # 头像
    shot[100:240, 13:183] = noise(170, 140, 3)  # 第一条的图片

    def read(crop):
        return [TextBox("家庭群", 61, 10, 60, 16, 0.99), TextBox("张三 发布了", 61, 32, 80, 14, 0.99),
                TextBox("周末去徒步", 13, 62, 100, 18, 0.99), TextBox("5272", 490, 250, 40, 16, 0.99),
                TextBox("周末徒步群", 61, 270, 80, 16, 0.99), TextBox("李四 发布了", 61, 292, 80, 14, 0.99),
                TextBox("路线定好了", 13, 322, 100, 18, 0.99)]

    from cyber_worker.automation.locator.text import volatile

    blocks = read_region(shot, 1.0, (0, 0, 680, 520), read, skip=volatile)
    assert [(b.who, b.text) for b in blocks] == [("家庭群", "张三 发布了\n周末去徒步\n[图片]"),
                                                ("周末徒步群", "李四 发布了\n路线定好了")]


def test_comment_section_with_nested_replies():
    """B站评论区：主评论头像大、名字在右、内容在名字下面；楼中楼回复的头像小一圈、缩进到主评论名字的起点，
    「名字 [LV5] 内容」写在一行。等级图标是横长、描了边的小框，不算名字也不算内容；
    发布时间那一行、「共 8 条回复，点击查看」都不是谁说的话。"""
    shot = np.full((420, 900, 3), 255, np.uint8)
    shot[20:70, 55:105] = noise(50, 50, 1)  # 主评论头像
    shot[150:176, 116:142] = noise(26, 26, 2)  # 回复的小头像
    shot[154:170, 230:256] = 255
    shot[154:156, 230:256] = 0  # 「LV5」图标的上边框
    shot[168:170, 230:256] = 0  # 下边框
    shot[154:170, 230:232] = 0
    shot[154:170, 254:256] = 0
    shot[158:166, 236:250:3] = 0  # 框里的字

    def read(crop):
        return [TextBox("张三", 116, 24, 40, 18, 0.99), TextBox("周末去徒步吗", 116, 54, 120, 20, 0.99),
                TextBox("2026-10-11 20:51 4817 回复", 116, 90, 240, 18, 0.99),
                TextBox("李四", 150, 152, 40, 18, 0.99), TextBox("LV5", 230, 154, 26, 16, 0.9),
                TextBox("我去，带上我", 264, 152, 120, 18, 0.99),
                TextBox("2026-10-11 22:49 1304 回复", 150, 186, 240, 18, 0.99),
                TextBox("共8条回复，点击查看", 116, 222, 180, 16, 0.99)]

    blocks = read_region(shot, 1.0, (0, 0, 900, 420), read)
    assert [(b.who, b.text) for b in blocks] == [("张三", "周末去徒步吗"), ("李四", "我去，带上我")]


def test_monitor_waits_for_the_chat_to_settle_before_reading(tmp_path):
    """刚打开的聊天还在加载（画面一直在变）：等它停稳了才读，不会读到半截。"""
    loading = noise(400, 300, 1)
    frames = iter([loading, noise(400, 300, 2), blank(), blank(), blank()])
    seen = []

    class SeeOcr(FakeOcr):
        def read(self, crop):
            seen.append(crop.copy())
            return super().read(crop)

    io = FakeIO(lambda: next(frames, blank()))
    runner = Runner(io, ScreenshotStorage(tmp_path / "shots"), MemoryAudit(), rng=random.Random(0),
                    sleep=lambda s: None, now=lambda: datetime(2026, 10, 30, 9, 0), ocr=SeeOcr())
    workflow = Workflow.model_validate({"name": "读群消息", "window": {"app": "QQ", "width": 400, "height": 300},
                                "steps": [{"id": "s01", "action": "read", "x": 0, "y": 40, "w": 400, "h": 200}]})
    assert runner.run(workflow, dry_run=True).status is RunStatus.OK
    assert seen and all(int(c.std()) == 0 for c in seen)  # 读的是停稳以后的那张（空白），不是还在变的


def test_text_screenshots_are_found_by_how_their_words_look():
    """文字截图（文档、表格、统计页）：字多、深色的还找不出边，find_images 不认。按字的样子认（用户的观察）：
    认出来是一小段一小段的：字比聊天的小一圈，或者一行里并排好几段短字。聊天是一行一大段，名字和消息交替，不算。"""
    from cyber_worker.automation.vision.read import small_print
    line = 17.0
    small = [TextBox(f"第{i}行写着小字", 70, 100 + 12 * i, 200, 10, 0.9) for i in range(5)]
    table = [TextBox(t, x, 300 + 18 * i, 30, 15, 0.9) for i in range(4) for t, x in (("标签", 70), ("12M", 240))]
    chat = [TextBox(t, 54, 500 + 40 * i, 60 + 150 * (i % 2), 17, 0.9)
            for i, t in enumerate(["张三", "周末一起去爬山吧，天气好像不错", "李四", "好呀几点集合"])]
    found = small_print(small + table + chat, line, [])
    assert len(found) == 2
    assert found[0][1] < 100 < found[0][1] + found[0][3] and found[1][1] < 300 < found[1][1] + found[1][3]
    assert small_print(chat, line, []) == []
    assert small_print(small, line, [(60, 90, 260, 80)]) == []  # 已经按边找到的图片里的字不再算


def test_a_card_screenshot_with_normal_sized_words_is_found_by_its_two_columns():
    """「Plan usage limits」卡片截图：字是正常大小，右边一列还挺长；中间空出一大块（左右两列）就是截图。
    聊天的一行被认成两段（夹着表情）时两段挨着，不算。"""
    from cyber_worker.automation.vision.read import small_print
    line = 17.0
    card = [TextBox("Plan usage limits", 65, 238, 131, 16, 0.9), TextBox("See all", 309, 238, 52, 15, 0.9),
            TextBox("5-hour limit", 65, 266, 72, 17, 0.9), TextBox("Resets at 3:50 PM 74%", 228, 267, 132, 15, 0.9),
            TextBox("Weekly all models", 66, 300, 110, 16, 0.9), TextBox("Resets Mon 8:00 PM 92%", 213, 301, 147, 14, 0.9)]
    assert len(small_print(card, line, [])) == 1
    emoji_split = [TextBox(t, x, 400 + 40 * i, w, 17, 0.9) for i in range(3)
                   for t, x, w in (("最近经常kyc", 60, 90), ("考虑清楚就上", 160, 100))]
    assert small_print(emoji_split, line, []) == []


def test_a_white_card_split_by_bolder_lines_is_still_one_picture():
    """一张白底文字截图，中间几行小标题字大一点，小字被隔成上下两块：顺着白底长到卡片边上，两块合成一张图。
    图外面（深色底）的名字、下面的说明不收进来；深色截图贴在深色面板上（底色分不开）不长，免得吞掉旁边的消息。"""
    from cyber_worker.automation.vision.read import small_print
    line = 17.0
    shot = np.full((700, 600, 3), 31, np.uint8)  # 聊天背景占大半（卡片只是其中一条消息）
    shot[50:330, 60:360] = 250  # 白卡片
    top = [TextBox(f"小字{i}", 90, 70 + 12 * i, 150, 10, 0.9) for i in range(4)]
    bold = [TextBox("弓床弩：", 80, 125, 60, 16, 0.9)]
    bottom = [TextBox(f"小字{i}", 90, 150 + 12 * i, 150, 10, 0.9) for i in range(4)]
    found = small_print(top + bold + bottom, line, [], shot)
    assert len(found) == 1
    x, y, w, h = found[0]
    assert x <= 61 and y <= 51 and x + w >= 359 and y + h >= 329 and y + h <= 331  # 正好是卡片
    dark = np.full((700, 600, 3), 31, np.uint8)
    dark[50:330, 60:360] = 24  # 深色面板，和背景几乎一样
    x, y, w, h = small_print(top, line, [], dark)[0]
    assert y > 60 and y + h < 125  # 没往外长：还是那几行小字的框


def test_a_name_pushed_far_right_by_a_title_still_belongs_to_its_avatar():
    """QQ「LV26 AI人才 狐冷冷」：头衔在前，名字被挤得离头像远（出了名字的位置），又比头衔高一个像素先被排到，
    以前没人认领，头衔被当成名字、真名字丢了。贴在头衔后面、同一行的字还是这条的名字；头衔不列出来。"""
    lh = 15.0
    avatar = Block("image", "", 0, 0, 34, 34)
    title = Block("text", "LV26 AI人才", 42, 3, 64, 14)
    name = Block("text", "狐冷冷", 105.6, 1, 42, 16)
    said = Block("text", "有点小了", 45, 28, 60, 19)
    out, _ = messages([title, name, said], [(avatar, "left")], lh, bare=lambda b, a, side: not b.text.startswith("LV"),
                      tag=lambda b: b.text.startswith("LV"))
    assert [(b.who, b.text) for b in out] == [("狐冷冷", "有点小了")]


def test_a_box_across_the_whole_region_is_not_a_picture():
    """区域底边切断的半条消息（头像、名字、引用框连成一片）找出来横跨整个区域：不是图片，聊天里的图片左边总有头像那一列。"""
    shot = np.full((300, 400, 3), 31, np.uint8)
    shot[240:300, 0:400] = noise(400, 60, 3)
    assert find_images(shot, [], 1.0) == []


def test_a_fancy_bubble_with_sentences_is_not_a_picture():
    """QQ 会员的黄色个性气泡：边上一圈花纹，边缘多、字只占一小块，像张图片。里面是两句正常大小的长话、字背后是一整片
    纯色（用户的观察）：是气泡，不是图片。照片里的长句子背后有明暗，还是图片。"""
    from cyber_worker.automation.vision.read import fancy_bubble
    shot = np.full((300, 500, 3), 31, np.uint8)
    shot[40:200, 40:460] = (60, 180, 240)  # 黄色气泡
    shot[40:52, 40:460] = noise(420, 12, 1)  # 上下的花纹
    shot[188:200, 40:460] = noise(420, 12, 2)
    lines = [(60, 90, 300, 16), (60, 130, 360, 16)]
    g = cv2.cvtColor(shot, cv2.COLOR_BGR2GRAY)
    assert fancy_bubble(g, (40, 40, 420, 160), lines)
    photo = shot.copy()
    photo[40:200, 40:460] = noise(420, 160, 5)
    assert not fancy_bubble(cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY), (40, 40, 420, 160), lines)
    assert not fancy_bubble(g, (40, 40, 420, 160), lines[:1])  # 只有一行：可能是视频封面上的标题


def test_a_photo_touching_the_window_border_is_still_a_photo():
    """窗口边框、动态之间的分隔线是贯穿整块的直线：挨着它的照片不能和它连成一整块被丢掉。"""
    from cyber_worker.automation.vision.read import find_images
    crop = np.full((400, 600, 3), 30, np.uint8)
    crop[396, :] = 200                                    # 窗口底边
    crop[:, 596] = 200                                    # 窗口右边
    crop[300:396, 100:220] = np.random.default_rng(1).integers(0, 255, (96, 120, 3), dtype=np.uint8)
    got = find_images(crop, [], 1.0)
    assert any(abs(x - 100) <= 4 and abs(w - 120) <= 8 for x, y, w, h in got), got
