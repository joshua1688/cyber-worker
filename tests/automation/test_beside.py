"""头像旁边的图片按「和底板不是一个颜色」量：深色截图、细长截图、空白底框、长气泡。"""
import cv2
import numpy as np
import pytest

from cyber_worker.automation.vision.beside import caption, picture_beside
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.automation.vision.read import find_images, read_region

PANEL = 34
W, H, FACE = 640, 700, 35


def chat(pictures):
    """右边一列头像，每个旁边（左边）画一块 (宽, 高, 底色, 画不画东西)；返回画面和头像的框。"""
    shot, y, faces = np.full((H, W, 3), PANEL, np.uint8), 40, []
    rng = np.random.default_rng(3)
    for w, h, ground, drawn in pictures:
        shot[y:y + FACE, W - 48:W - 48 + FACE] = rng.integers(90, 255, (FACE, FACE, 3), dtype=np.uint8)
        x = W - 54 - w
        shot[y:y + h, x:x + w] = ground
        for k in range(8 if drawn else 0):  # 零散的花纹，不描边
            cv2.rectangle(shot, (x + w // 4, y + 10 + k * h // 9), (x + w // 4 + w // 3, y + 14 + k * h // 9), (200, 160, 60), -1)
        faces.append((W - 48, y, FACE, FACE))
        y += h + 40
    return shot, faces


@pytest.mark.parametrize("w,h", [(320, 147), (48, 300)])
def test_a_dark_picture_on_a_dark_panel_is_a_message(w, h):
    shot, _ = chat([(w, h, PANEL - 5, True), (200, 130, 120, True)])
    label = TextBox("星期六 20:56", 280, 10, 80, 18, 1.0)
    got = [b for b in read_region(shot, 1.0, (0, 0, W, H), lambda c: [label], stamp=lambda t: t.startswith("星期"))
           if b.kind != "time"]
    assert [(b.who, b.text, len(b.pics)) for b in got] == [("我", "[图片]", 1)] * 2
    assert abs(got[0].pics[0][3] - h) <= 8


def test_a_blank_box_and_a_long_bubble_are_not_pictures():
    panel, span = np.full(3, PANEL), (0, W)
    shot, faces = chat([(300, 160, PANEL + 20, False)])
    assert picture_beside(shot, panel, faces[0], "right", span, []) is None
    shot, faces = chat([(300, 160, PANEL + 20, True)])
    lines = [(W - 340, 50 + k * 24, 260, 18) for k in range(6)]
    assert picture_beside(shot, panel, faces[0], "right", span, lines) is None
    assert picture_beside(shot, panel, faces[0], "right", span, []) is not None


def test_a_cover_with_a_video_file_name_is_one_video_not_a_picture_and_a_file():
    words = [("角标", 10.0), ("周末爬山-211110.mp4", 150.0), ("24.18 MB 已发送", 170.0)]
    assert caption(words) == "[视频] 周末爬山-211110.mp4 24.18 MB 已发送"
    assert caption([("哈哈哈", 20.0)]) == "[图片] 哈哈哈" and caption([]) == "[图片]"


@pytest.mark.parametrize("on_face", [False, True])
def test_right_aligned_pictures_do_not_cut_off_the_column_of_faces(on_face):
    """几张图的右边缘连成一条线，像分栏线；头像上印的字认没认出来，结果都一样。"""
    shot, faces = chat([(54, 270, PANEL - 14, True), (320, 147, 70, True), (330, 160, 120, True)])
    shot = shot[30:660]
    words = [TextBox("12/11 15:12", 280, 0, 80, 14, 1.0), TextBox("本间", 340, faces[1][1] + 30, 20, 10, 1.0)]
    if on_face:
        words += [TextBox("在啊怎么啦", x + 3, y - 30 + 18, 28, 11, 1.0) for x, y, _, _ in faces]
    got = read_region(shot, 1.0, (0, 0, W, 630), lambda c: list(words), stamp=lambda t: ":" in t)
    assert [(b.who, len(b.pics)) for b in got if b.kind != "time"] == [("我", 1)] * 3


def test_little_icons_and_smudged_words_inside_a_screenshot_stay_inside_it():
    """缩小的截图里：方图标不是对面的头像，认不准的碎字不写，先圈出一小条的换成整张图。"""
    shot, faces = chat([(320, 150, PANEL - 10, True), (200, 130, 120, True)])
    y = faces[0][1]
    icon = np.random.default_rng(5).integers(90, 255, (22, 22, 3), dtype=np.uint8)
    shot[y + 60:y + 82, 275:297] = icon
    words = [TextBox("星期六 20:56", 280, 10, 80, 18, 1.0), TextBox("USN0", 560, y + 125, 16, 8, 0.6),
             *(TextBox(t, 300, y + 55 + k * 9, 25, 8, 0.6) for k, t in enumerate(("本间", "三二100", "陈胶量置")))]
    got = read_region(shot, 1.0, (0, 0, W, H), lambda c: list(words), read_line=lambda c: "“ .", stamp=lambda t: ":" in t)
    assert [(b.who, b.text, len(b.pics)) for b in got if b.kind != "time"] == [("我", "[图片]", 1)] * 2


def test_a_flickering_window_edge_does_not_turn_the_whole_chat_into_one_picture():
    """窗口右边那条半透明的边断断续续地成了一条线：挨着它的图不能顺着它连成从顶到底的一大块。"""
    shot = np.full((H, W, 3), PANEL, dtype=np.uint8)
    shot[100:220, 300:] = np.random.default_rng(2).integers(0, 255, (120, W - 300, 3), dtype=np.uint8)
    for y in range(0, H, 14):
        shot[y:y + 10, -1] = 200
    (_, y, _, h), = find_images(shot, [], 1.0)
    assert y >= 95 and h <= 130


def test_a_centred_time_label_is_a_label_even_when_no_face_was_found():
    """第一屏没认出头像（图只露出一半）：居中的时间还是时间标签，不是「星期六20」说了「56」；靠左的时间跟着内容，不算标签。"""
    shot = np.full((H, W, 3), PANEL, dtype=np.uint8)

    def read(x):
        words = [TextBox("某个聊天的名字", 13, 56, 150, 18, 1.0), TextBox("星期六20:56", x, 279, 80, 18, 1.0)]
        got = read_region(shot, 1.0, (0, 0, W, H), lambda c: words, stamp=lambda t: t.startswith("星期"))
        return [(b.who, b.text, b.kind) for b in got if "20" in b.text or b.who]

    assert read(W / 2 - 40) == [(None, "星期六20:56", "time")]
    assert read(13) == [(None, "星期六20:56", "text")]


def test_words_of_a_shrunken_screenshot_are_not_quoted():
    """缩小的截图：大半认不准，碰巧把握高的几个也不要；表情包、海报上几个清楚的大字照留，夹着一两个认不准的只去掉那几个。"""
    from cyber_worker.automation.vision.beside import caption, legible
    from cyber_worker.automation.vision.ocr import TextBox

    def boxes(*words):
        return [TextBox(t, 0, 20.0 * i, 40, h, s) for i, (t, s, h) in enumerate(words)]

    def said(words, tall=0.0):
        return caption(legible(words, {b.text for b in words if b.score < 0.8}, tall))

    shrunk = boxes(("日礼地在用", 0.65, 8), ("免费报置", 0.69, 8), ("ah Cl", 0.81, 8), ("限%", 0.67, 8), ("MT", 0.92, 7))
    assert said(shrunk) == "[图片]"
    assert said(boxes(("哈哈哈", 0.99, 20))) == "[图片] 哈哈哈"
    poster = boxes(("开业酬宾", 0.99, 30), ("全场五折", 0.98, 24), ("地址", 0.9, 12), ("x", 0.5, 9))
    assert said(poster) == "[图片] 开业酬宾 全场五折 地址"
    assert said(boxes(("标题", 0.99, 30), ("小字", 0.95, 6)), tall=10) == "[图片] 标题"


@pytest.mark.parametrize("side,other", [("left", "right"), ("right", "left")])
def test_one_dark_screenshot_on_the_other_side_still_belongs_to_its_face(side, other):
    """整段只有一条是另一边发的、又是张只认出一小块的截图：头像照两边对称认出来，图归它，框补到头像边上。"""
    from cyber_worker.automation.vision.avatars import Block, avatar_column
    from cyber_worker.automation.vision.read import messages

    def at(which, away, w):  # 离这一边 away 那么远、w 宽的横坐标
        return away if which == "left" else W - away - w
    faces = [Block("image", "", at(side, 16, 35), y, 35, 35) for y in (10, 150)]
    faces.append(Block("image", "", at(other, 17, 35), 400, 35, 36))
    icon = Block("image", "", at(other, 90, 34), 430, 34, 40)  # 截图里的方块：离边远，不对称
    words = [Block("text", "先看这个链接", at(side, 60, 120), y, 120, 16) for y in (40, 180)]
    part = Block("image", "[图片]", at(other, 230, 150), 440, 150, 60)
    got = avatar_column([*faces, icon], [*words, part], 0, W, 10)
    assert [(f.y, s) for f, s in got] == [(10, side), (150, side), (400, other)]
    said, loose = messages([*words, part], got, 10)
    last = max(said, key=lambda b: b.y)
    assert len(said) == 3 and last.text == "[图片]" and not loose
    near = last.pics[0]
    assert (near[0] if other == "left" else W - near[0] - near[2]) == 52  # 挨着头像
