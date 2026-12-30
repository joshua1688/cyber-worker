"""代聊的人发来的表情包、照片：看一眼画的是什么再回，同一张只看一次，没看清不猜。"""
import cv2
import numpy as np
from test_wingman import SPEC, WARM, Answers, book

from cyber_worker.adapters.monitors import pictures_in
from cyber_worker.automation.runner import ReadResult
from cyber_worker.automation.vision.read import Block
from cyber_worker.engine import picture_note
from cyber_worker.engine.ports.monitor import MonitorRun, Piece
from cyber_worker.engine.tone.generator import Draft, Persona
from cyber_worker.engine.workflow.reply import ReplyDrafter
from cyber_worker.studio.wiring.pictures import PictureEyes
from cyber_worker.studio.wiring.wingman import coach


def picture(seed):
    img = np.random.default_rng(seed).integers(0, 255, (8, 8, 3), np.uint8)
    return cv2.imencode(".jpg", cv2.resize(img, (120, 120), interpolation=cv2.INTER_NEAREST))[1].tobytes()


class Looks:
    model = "m"

    def __init__(self, *said):
        self.said, self.asked = list(said), 0

    def chat(self, messages, **kw):
        assert messages[0].images
        self.asked += 1
        return self.said.pop(0)


def drafts(eyes, *runs):
    b, added = book(), []
    b.start("小林", monitor="和小林聊天")
    d = ReplyDrafter(lambda: Answers(*[WARM] * 5), lambda: Persona(name="我"), lambda **kw: added.append(kw) or len(added),
                     draft=lambda llm, p, item, edits: Draft(True, "好", "哈哈", ""), coach=coach(b, lambda e: None), eyes=eyes)
    for lines, new in runs:
        d.handle(SPEC, MonitorRun("t", True, new=lines[-new:], screen=lines))
    return added, b


def test_a_sticker_alone_gets_a_reply_to_what_it_means():
    llm = Looks("表情包：熊猫头捂着脸，很委屈", "照片：一碗火锅")
    panda, food = Piece("image", "[图片]", "小林", pics=(picture(1),)), Piece("image", "[图片]", "小林", pics=(picture(2),))
    first = [Piece("text", "先忙", "我"), panda]
    added, b = drafts(PictureEyes(lambda: llm), (first, 1), ([*first, Piece("text", "吃了", "我"), food], 1))
    assert [a["said"] for a in added] == ["[表情包：熊猫头捂着脸，很委屈]", "[照片：一碗火锅]"]
    assert llm.asked == 2 and any("很委屈" in x for x in b.get("小林").talk)


def test_an_unclear_picture_is_left_as_it_was():
    lines = [Piece("text", "先忙", "我"), Piece("image", "[图片]", "小林", pics=(picture(1),))]
    assert drafts(PictureEyes(lambda: Looks("我看不太清楚")), (lines, 1))[0] == []
    assert drafts(None, (lines, 1))[0] == []


def test_the_same_picture_is_asked_once():
    llm = Looks("照片：一只橘猫")
    eyes, img = PictureEyes(lambda: llm), picture(3)
    again = cv2.imencode(".jpg", cv2.imdecode(np.frombuffer(img, np.uint8), 1), [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes()
    assert eyes.known(img) == "" and eyes.look(img) == eyes.look(again) == eyes.known(again) == "照片：一只橘猫"
    assert llm.asked == 1 and eyes.known(picture(4)) == ""


def test_only_their_pictures_are_cut_out():
    shot = np.full((200, 200, 3), 90, np.uint8)
    b = Block("image", "[图片]", 10, 10, 60, 60, who="对方", pics=((12, 12, 40, 30),))
    read = ReadResult("s01", [b], shot, 2.0)
    assert cv2.imdecode(np.frombuffer(pictures_in(read, b)[0], np.uint8), 1).shape[:2] == (60, 80)
    mine = Block("image", "[图片]", 10, 10, 60, 60, who="我")
    assert pictures_in(read, mine) == () and pictures_in(ReadResult("s01", [b]), b) == ()


def test_only_the_asked_format_counts():
    assert picture_note.describe(Looks("「表情包：猫[比心]」"), b"x") == "表情包：猫（比心）"
    assert picture_note.describe(Looks("这是一张图"), b"x") == ""


def test_a_shifted_crop_is_the_same_but_a_changed_face_is_not():
    page = np.full((200, 200, 3), 235, np.uint8)
    cv2.circle(page, (100, 100), 45, (20, 20, 20), 3)
    cv2.circle(page, (85, 90), 5, (20, 20, 20), -1)
    cv2.circle(page, (115, 90), 5, (20, 20, 20), -1)
    smile, cry = page.copy(), page.copy()
    cv2.ellipse(smile, (100, 110), (18, 12), 0, 0, 180, (20, 20, 20), 3)
    cv2.ellipse(cry, (100, 125), (18, 12), 0, 180, 360, (20, 20, 20), 3)

    def cut(img, x, y, w, h):
        return cv2.imencode(".jpg", img[y:y + h, x:x + w])[1].tobytes()
    llm = Looks("表情包：笑脸", "表情包：哭脸")
    eyes = PictureEyes(lambda: llm)
    assert eyes.look(cut(smile, 50, 50, 100, 100)) == eyes.look(cut(smile, 48, 51, 104, 98)) == "表情包：笑脸"
    assert eyes.look(cut(cry, 50, 50, 100, 100)) == "表情包：哭脸"
