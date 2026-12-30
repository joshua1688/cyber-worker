"""反馈的截图：只抹要紧的隐私，别的留着；没查成的整张抹。"""
import json

import numpy as np
import pytest

from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.engine import screen_privacy
from cyber_worker.studio import feedback_shot

ROWS = ("杭州东 13:44", "张三", "¥55", "回复 张三：好吃", "电话 13800001111")


class Judge:
    def __init__(self, answer):
        self.answer = answer

    def chat(self, messages, **_):
        assert messages[-1].images
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer, ensure_ascii=False)


def _shot():
    img = np.full((600, 800, 3), 240, np.uint8)
    for i in range(len(ROWS)):
        img[100 * i + 40:100 * i + 60, 100:300:4] = 0
    img[150:190, 600:640] = np.random.default_rng(0).integers(0, 255, (40, 40, 3), dtype=np.uint8)
    return img


def _read(img):
    """一行还看得出笔画（竖条）才认得出字；放大过的图位置跟着放大。"""
    k = img.shape[1] // 800
    return [TextBox(t, 100 * k, (100 * i + 40) * k, 200 * k, 20 * k, .9) for i, t in enumerate(ROWS)
            if img[(100 * i + 50) * k, 100 * k:300 * k].std() > 20]


def _changed(a, b, i):
    return bool((a[100 * i + 40:100 * i + 60, 100:300] != b[100 * i + 40:100 * i + 60, 100:300]).any())


def test_only_private_words_and_pictures_are_masked():
    img = _shot()
    out, whole = feedback_shot.mask(img, _read, Judge({"lines": [1], "photos": [[750, 250, 800, 316]]}))
    assert not whole
    assert [_changed(img, out, i) for i in range(5)] == [False, True, False, True, True]  # 名字再出现的、手机号不靠模型
    assert out[152:188, 602:638].std(axis=(0, 1)).max() < 1


@pytest.mark.parametrize("answer", ["看不懂", {"lines": []},
                                    {"lines": [], "photos": [["左", 1, 2, 3]]}])
def test_an_unclear_answer_masks_everything(answer):
    img = _shot()
    out, whole = feedback_shot.mask(img, _read, Judge(answer))
    assert whole and all(_changed(img, out, i) for i in range(5))


def test_without_a_local_model_everything_is_masked():
    img = _shot()
    out, whole = feedback_shot.mask(img, _read, None)
    assert whole and all(_changed(img, out, i) for i in range(5))


def test_a_long_private_line_is_not_searched_for_as_a_name():
    lines = ["张三", "张三和李四", "今天天气真不错我们一起去爬山吧好不好", "今天天气"]
    assert screen_privacy.spread(lines, frozenset({0, 2})) == {0, 1, 2}


@pytest.mark.parametrize(("text", "private"), [
    ("小黄人与大怪兽", False), ("妈妈：晚上回来吃饭吗", False), ("昵称：小鱼干", False), ("播放 12345678", False),
    ("13800001111", True), ("me@example.com", True), ("密码：hunter2abc", True), ("110101199003078515", True)])
def test_only_what_matters_has_a_fixed_shape(text, private):
    assert screen_privacy.has_private(text) is private
