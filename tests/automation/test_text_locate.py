"""按文字找点击：比对规则、选哪一处、runner 里的找 / 等 / 中止，以及 OCR 模型的下载和字表。"""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fakes import FakeIO, MemoryAudit
from helpers import Steady
from pydantic import ValidationError

from cyber_worker.automation.audit.logger import StepStatus
from cyber_worker.automation.locator.text import closest_text, locate_text, normalize, suggest
from cyber_worker.automation.runner import Runner, RunStatus
from cyber_worker.automation.schema import Click, Hover, Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.automation.vision.ocr import Ocr, TextBox

BLANK = np.full((300, 400, 3), 255, np.uint8)


def box(text, x, y, w=60, h=20, score=0.99):
    return TextBox(text, x, y, w, h, score)


def click(text="张三", match="exact", box_at=(100, 40, 60, 20), at=(110, 50), **extra):
    """录制时「张三」在 (100, 40, 60×20)，点在它左边一点的 (110, 50)。"""
    t = {"text": text, "match": match, **extra}
    if box_at:
        t.update(zip("xywh", box_at))
    return Click(id="s01", x=at[0], y=at[1], locate="text", text_target=t)


# ---- 比对 ----

def test_normalize_ignores_width_case_and_spaces():
    assert normalize("ＯＫ，收 到") == normalize("ok,收到")
    assert normalize("发送(S)") == normalize("发送 （Ｓ）")


def test_exact_does_not_match_a_longer_name():
    """认字不做模糊匹配：「张三丰」不是「张三」，点错人比找不到危险。"""
    loc = locate_text(click(), "张三", BLANK, 1.0, lambda _: [box("张三丰", 100, 40)])
    assert not loc.found and loc.closest == "张三丰"


def test_contains_clicks_on_the_words_not_the_line_centre():
    line = box("李四: 文档已更新", 100, 100, w=180)  # 汉字算 2 个字宽，「:」和空格各算 1 个
    loc = locate_text(click("文档", "contains", box_at=None, at=(0, 0)), "文档", BLANK, 1.0, lambda _: [line])
    unit = 180 / 16  # 一共 16 个字宽；「文档」从第 6 个字宽开始，占 4 个，中心在第 8 个
    assert loc.found and abs(loc.x - (100 + 8 * unit)) < 0.2 and loc.y == 110


def test_nearest_of_several_matches_and_offset_kept():
    boxes = [box("张三", 100, 240), box("张三", 100, 70)]  # 第二个离录制位置 (100, 40) 更近
    loc = locate_text(click(), "张三", BLANK, 1.0, lambda _: boxes)
    assert loc.found and loc.count == 2
    assert (loc.dx, loc.dy) == (0, 30) and (loc.x, loc.y) == (110, 80)  # 点击处相对字的位置不变


def test_without_recorded_box_clicks_the_middle_of_the_text():
    loc = locate_text(click(box_at=None), "张三", BLANK, 1.0, lambda _: [box("张三", 200, 100)])
    assert (loc.x, loc.y) == (230, 110)


def test_region_and_retina_scale():
    """只认 region 里的那块；Retina（2 倍）截图里的像素换回点。"""
    seen = []

    def read(img):
        seen.append(img.shape)
        return [box("张三", 20, 20, 120, 40)]  # 区域里的像素坐标

    shot = np.zeros((600, 800, 3), np.uint8)
    step = click(box_at=None, region={"x": 50, "y": 100, "w": 200, "h": 100})
    loc = locate_text(step, "张三", shot, 2.0, read)
    assert seen == [(200, 400, 3)]
    assert (loc.x, loc.y) == (50 + (20 + 60) / 2, 100 + (20 + 20) / 2)


def test_closest_text_only_when_somewhat_similar():
    assert closest_text([box("设置", 0, 0), box("张三丰", 0, 0)], "张三") == "张三丰"
    assert closest_text([box("设置", 0, 0)], "张三") == ""


# ---- 录制时自动选 ----

CHATS = [box("张三", 100, 40), box("明天几点开会？", 100, 64, w=120, h=16), box("10:32", 330, 40, w=40),
         box("张三丰的小…", 100, 110, w=96), box("昨天", 330, 110, w=30), box("产品讨论群", 100, 180, w=80)]


def test_suggest_text_under_the_click():
    t = suggest(CHATS, 120, 50)
    assert (t.text, t.match, t.box) == ("张三", "exact", (100, 40, 60, 20))


def test_suggest_from_the_avatar_on_the_same_row():
    """点的是这一行的头像（字左边 60 点）：也算点的是这个名字。圆角头像常被认成「0」，不能当成点的是它。"""
    t = suggest([*CHATS, box("0", 30, 100, w=50, h=50)], 50, 120)
    assert t.text == "张三丰的小" and t.match == "contains"  # 显示不全：去掉省略号、改成包含


def test_changing_text_is_not_usable():
    from cyber_worker.automation.locator.text import usable

    for t in ["10:32", "昨天", "昨天 21:30", "星期二", "周二 08:15", "下午 3:05", "10/28", "2026/10/28", "99+", "3分钟前", "0"]:
        assert not usable(t), t
    for t in ["张三", "产品讨论群", "OK", "张三 2号", "文件传输助手"]:
        assert usable(t), t


def test_no_suggestion_for_changing_or_repeated_text():
    assert suggest(CHATS, 345, 50) is None  # 时间每次都不一样
    assert suggest(CHATS, 340, 118) is None  # 昨天
    assert suggest([*CHATS, box("产品讨论群", 100, 400, w=80)], 120, 188) is None  # 窗口里有两处
    assert suggest(CHATS, 300, 260) is None  # 点在空白处，附近没有字


def test_cut_off_name_clicks_where_it_was_recorded():
    """「张三丰的小…」改成包含「张三丰的小」：没挪位置时执行算出来的偏移是 0，不会因为去掉了省略号往左偏。"""
    line = box("张三丰的小…", 100, 110, w=96)
    t = suggest([line], 60, 120)
    step = Click(id="s01", x=60, y=120, locate="text", text_target=t.model_dump())
    loc = locate_text(step, t.text, BLANK, 1.0, lambda _: [line])
    assert loc.found and (loc.dx, loc.dy) == (0, 0) and (loc.x, loc.y) == (60, 120)


def test_icon_read_as_a_letter_is_dropped():
    """「G 编辑个性签名」的 G 是图标：去掉它按「包含」找，没挪位置时偏移还是 0。"""
    line = box("G 编辑个性签名", 100, 40, w=150)
    t = suggest([line], 160, 50)
    assert (t.text, t.match) == ("编辑个性签名", "contains")
    step = Click(id="s01", x=160, y=50, locate="text", text_target=t.model_dump())
    loc = locate_text(step, t.text, BLANK, 1.0, lambda _: [line])
    assert loc.found and (loc.dx, loc.dy) == (0, 0)
    assert suggest([box("A plan", 100, 40)], 120, 50).text == "A plan"  # 后面是英文的不动


def test_preview_line_gives_the_name_above_it():
    """会话一行两行字：点在第二行（最后一条消息，每来一条就变）上也按上面的名字找；隔得开的菜单项不算一项。"""
    rows = [box("全体成员", 116, 296, w=64, h=21), box("初步方案已经发群里了", 115, 316, w=150, h=21),
            box("转发", 116, 400, w=40, h=18), box("删除", 116, 432, w=40, h=18)]
    assert suggest(rows, 75, 326).text == "全体成员"  # 点头像，高度正好在第二行
    assert suggest(rows, 150, 326).text == "全体成员"  # 直接点在消息上
    assert suggest(rows, 130, 440).text == "删除"  # 菜单项上面那项隔着 14 点，不是同一项


def test_contains_suggestion_must_be_unique_too():
    """「张三丰的小…」改成包含「张三丰的小」以后，别处也包含它就不算独一无二。"""
    boxes = [*CHATS, box("张三丰的小号", 100, 300, w=100)]
    assert suggest(boxes, 120, 120) is None


# ---- 先找附近 ----

def test_near_first_then_whole_window():
    """记了录制位置的：先认附近一小块，找到了就不认整个窗口；附近没有再认整个窗口。"""
    shot = np.zeros((600, 800, 3), np.uint8)
    shapes = []

    def read(img):
        shapes.append(img.shape[:2])
        return [box("张三", 20, 20)] if len(shapes) == 1 else []

    loc = locate_text(click(), "张三", shot, 1.0, read)
    assert loc.found and shapes == [(260, 380)]  # 0..260 × 0..380：(100, 40, 60×20) 往外各扩 160 / 120（贴边截掉）

    shapes.clear()
    def far(img):  # 字挪到了附近那一块外面：只有认整个窗口才找得到
        shapes.append(img.shape[:2])
        return [box("张三", 600, 500)] if img.shape[0] == 600 else []

    loc = locate_text(click(), "张三", shot, 1.0, far)
    assert loc.found and shapes == [(260, 380), (600, 800)] and (loc.dx, loc.dy) == (500, 460)


# ---- 步骤格式 ----

def test_locate_text_requires_text_target():
    with pytest.raises(ValidationError, match="需要 text_target"):
        Click(id="s01", x=1, y=2, locate="text")


def test_text_target_box_all_or_nothing():
    with pytest.raises(ValidationError, match="要么都写"):
        click(box_at=None, x=1)


def test_locate_overrides_use_target():
    image = {"image": "a.png", "x": 0, "y": 0, "w": 9, "h": 9}
    assert Click(id="s", x=1, y=1, target=image).finds_target  # 旧文件：有目标图就按图找
    s = Click(id="s", x=1, y=1, target=image, locate="text", text_target={"text": "a"})
    assert s.finds_text and not s.finds_target
    assert not Click(id="s", x=1, y=1, target=image, locate="coord").finds_target


# ---- runner ----

class FakeOcr:
    """按顺序给出每次认出的字（最后一次一直重复），模拟字在执行过程中出现。"""

    def __init__(self, *frames):
        self.frames = list(frames)
        self.n = 0
        self.loaded = 0

    def load(self):
        self.loaded += 1

    def read(self, img):
        f = self.frames[min(self.n, len(self.frames) - 1)]
        self.n += 1
        return f


@pytest.fixture
def env(tmp_path):
    def make(ocr):
        io = FakeIO(lambda: BLANK)
        audit = MemoryAudit()
        slept = []
        runner = Runner(io, ScreenshotStorage(tmp_path / "shots"), audit, rng=Steady(0),
                        sleep=slept.append, now=lambda: datetime(2026, 10, 30, 9, 0), ocr=ocr)
        return io, audit, runner, slept
    return make


def workflow(step=None, **extra):
    step = step or {"id": "s01", "action": "click", "x": 110, "y": 50, "locate": "text",
                    "text_target": {"text": "张三", "x": 100, "y": 40, "w": 60, "h": 20, "timeout": 2}}
    return Workflow.model_validate({"name": "m", "window": {"app": "QQ", "width": 400, "height": 300},
                                "steps": [step], **extra})


def clicked_at(io):
    (_, (x, y), _), = [c for c in io.calls if c[0] == "click"]
    return x - 100, y - 50  # 窗口原点 (100, 50)


def test_text_moved_still_clicks_it(env):
    io, audit, runner, _ = env(FakeOcr([box("张三", 100, 140)]))
    r = runner.run(workflow())
    assert r.status is RunStatus.OK
    x, y = clicked_at(io)
    assert abs(x - 110) <= 2 and abs(y - 150) <= 2
    assert "按文字找到「张三」，位置偏了 +0, +100（置信度 0.99）" in audit.entries[-1].detail


def test_waits_for_text_then_clicks(env):
    ocr = FakeOcr([], [], [box("张三", 100, 40)])
    _, audit, runner, _ = env(ocr)
    assert runner.run(workflow()).status is RunStatus.OK
    assert ocr.n == 3 + 1  # 走完后再看一眼有没有被网站拦住
    assert "位置没变" in audit.entries[-1].detail


def test_text_never_appears_aborts_without_clicking(env):
    io, audit, runner, slept = env(FakeOcr([box("张三丰", 100, 40)]))
    r = runner.run(workflow())
    assert r.status is RunStatus.ABORTED
    assert r.reason == "s01 没找到文字「张三」（等了 2 秒，画面里最像的是「张三丰」）"
    assert not [c for c in io.calls if c[0] == "click"]  # 不会退回去点旧坐标
    assert audit.entries[-1].status is StepStatus.ABORTED and audit.entries[-1].screenshot
    assert 1.9 <= sum(slept) <= 2.1


def test_text_with_variable(env):
    step = {"id": "s01", "action": "click", "x": 110, "y": 50, "locate": "text", "text_target": {"text": "{好友}"}}
    io, audit, runner, _ = env(FakeOcr([box("张三", 100, 40), box("李四", 100, 90)]))
    r = runner.run(workflow(step, variables=["好友"]), variables={"好友": "李四"})
    assert r.status is RunStatus.OK and abs(clicked_at(io)[1] - 100) <= 2
    assert "找到「李四」" in audit.entries[-1].detail


def test_several_matches_noted(env):
    _, audit, runner, _ = env(FakeOcr([box("张三", 100, 40), box("张三", 100, 200)]))
    runner.run(workflow())
    assert "窗口里有 2 处，点了离录制位置最近的" in audit.entries[-1].detail


def test_hover_by_text(env):
    step = {"id": "s01", "action": "hover", "x": 110, "y": 50, "seconds": 0.2, "locate": "text",
            "text_target": {"text": "张三"}}
    io, _, runner, _ = env(FakeOcr([box("张三", 200, 100)]))
    assert runner.run(workflow(step)).status is RunStatus.OK
    assert isinstance(workflow(step).steps[0], Hover)
    x, y = io.pos  # 停在了哪
    assert abs(x - 100 - 230) <= 3 and abs(y - 50 - 110) <= 3


def test_without_ocr_fails_with_plain_reason(env):
    _, _, runner, _ = env(None)
    r = runner.run(workflow())
    assert r.status is RunStatus.FAILED and r.reason == "没有配置文字识别，不能按文字找"


def test_engine_missing_says_what_to_do(env):
    def broken():
        raise ImportError("No module named 'onnxruntime'")

    _, audit, runner, _ = env(Ocr(broken))
    r = runner.run(workflow())
    assert r.status is RunStatus.FAILED and r.reason == "文字识别没装好（ImportError）：在项目目录运行 uv sync，再重启 studio"
    assert "OcrUnavailable" not in audit.entries[-1].detail


class FakeEngine:
    """假的 RapidOCR：记下认了几次。"""

    def __init__(self):
        self.calls = 0

    def __call__(self, img, **kw):
        self.calls += 1
        return SimpleNamespace(boxes=np.array([[[0, 0], [10, 0], [10, 8], [0, 8]], [[0, 9], [9, 9], [9, 12], [0, 12]]]),
                               txts=("张三", "■"), scores=(0.9, 0.3))


def test_engine_output_to_boxes_and_same_frame_read_once():
    """四个角 → 外接矩形，置信度太低的不要；一模一样的图不再认一遍，变了一个像素就重新认。"""
    engine = FakeEngine()
    o = Ocr(lambda: engine)
    img = np.zeros((20, 20, 3), np.uint8)
    assert o.read(img) == [TextBox("张三", 0, 0, 10, 8, 0.9)]
    assert o.read(img.copy()) == o.read(img) and engine.calls == 1
    img[0, 0] = 1
    o.read(img)
    assert engine.calls == 2


def test_nothing_recognised():
    o = Ocr(lambda: lambda img, **kw: SimpleNamespace(boxes=None, txts=None, scores=None))
    assert o.read(np.zeros((20, 20, 4), np.uint8)) == []


# ---- 真的认字（有中文字体时才跑）----

FONTS = ["/System/Library/Fonts/STHeiti Medium.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"]


def test_real_ocr_reads_a_chat_list():
    from PIL import Image, ImageDraw, ImageFont

    font = next((f for f in FONTS if Path(f).exists()), None)
    if font is None:
        pytest.skip("没有中文字体")
    img = Image.new("RGB", (480, 200), (245, 245, 245))
    d = ImageDraw.Draw(img)
    for i, name in enumerate(["张三", "张三丰", "文件传输助手"]):
        d.text((90, 20 + i * 60), name, font=ImageFont.truetype(font, 26), fill=(20, 20, 20))
    shot = np.array(img)[:, :, ::-1].copy()
    ocr = Ocr()
    assert [b.text for b in ocr.read(shot)] == ["张三", "张三丰", "文件传输助手"]
    step = click(box_at=(90, 20, 60, 30), at=(100, 35))
    loc = locate_text(step, "张三丰", shot, 1.0, ocr.read)
    assert loc.found and loc.count == 1 and abs(loc.y - 95) < 6


def test_tall_screenshot_is_read_in_overlapping_strips():
    """长截图（几千像素高）整张送进去会被缩小、字就糊了：切成一段段认，位置换回整张图；重叠处的字只算一次。"""
    calls = []

    def engine(img, **kw):
        calls.append(img.shape[0])
        y = img.shape[0] / 2  # 每段正中间一行字
        return SimpleNamespace(boxes=[np.array([[10, y - 8], [90, y - 8], [90, y + 8], [10, y + 8]])],
                               txts=[f"第{len(calls)}段"], scores=[0.99])

    o = Ocr(lambda: engine)
    boxes = o.read(np.zeros((3000, 400, 3), np.uint8))
    assert len(calls) == 3 and max(calls) <= 1200
    assert [b.text for b in boxes] == ["第1段", "第2段", "第3段"]
    assert boxes[1].y == 1040 + 600 - 8  # 第二段从 1040 开始
