"""录制结束时：按图认不出来的点击，点在固定、独一无二的字上就改成按文字找。"""

from types import SimpleNamespace

import numpy as np

from cyber_worker.automation.schema import Click, Hover, TypeText, Wait
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.studio.routes.record import _auto_texts

ROWS = [TextBox("张三", 200, 80, 80, 32, 0.99), TextBox("10:32", 660, 80, 80, 32, 0.99),
        TextBox("搜索", 60, 20, 60, 28, 0.99)]  # 像素，Retina 2 倍


class FakeOcr:
    def __init__(self, ready=True):
        self.ready = ready
        self.read_count = 0

    def read(self, img):
        self.read_count += 1
        return ROWS


def env(steps, ocr):
    frame = ("main", 2.0, np.zeros((10, 10, 3), np.uint8))
    rec = SimpleNamespace(press_frames={i: frame for i, _ in enumerate(steps)},
                          builder=SimpleNamespace(press_of={s.id: i for i, s in enumerate(steps)}),
                          step_frames={s.id: frame for s in steps})
    return SimpleNamespace(app=SimpleNamespace(runner=SimpleNamespace(ocr=ocr))), rec


def test_click_on_a_name_finds_it_by_text():
    steps = [Click(id="s01", x=110, y=48), Hover(id="s02", x=100, y=50)]
    st, rec = env(steps, FakeOcr())
    assert _auto_texts(st, steps, rec) == 2
    assert steps[0].locate == "text" and steps[0].text_target.text == "张三"
    assert steps[0].text_target.box == (100, 40, 40, 16)  # 换成了点
    assert steps[1].finds_text


def test_left_alone():
    image = {"image": "a.png", "x": 0, "y": 0, "w": 9, "h": 9}
    steps = [Click(id="s01", x=110, y=48, target=image),  # 按图认得出来的照旧按图
             Click(id="s02", x=350, y=48),  # 点在时间上：时间每次都不一样
             Click(id="s03", x=40, y=17), Wait(id="d01", seconds=0.5), TypeText(id="s04", text="hi")]  # 点输入框再打字
    st, rec = env(steps, FakeOcr())
    assert _auto_texts(st, steps, rec) == 0
    assert not any(getattr(s, "locate", None) for s in steps)


def test_not_ready_skips_without_reading():
    """文字识别还没加载好：不等它，照旧（停止录制不能被它拖慢）。"""
    steps = [Click(id="s01", x=110, y=48)]
    ocr = FakeOcr(ready=False)
    st, rec = env(steps, ocr)
    assert _auto_texts(st, steps, rec) == 0 and ocr.read_count == 0
    st.app.runner.ocr = None
    assert _auto_texts(st, steps, rec) == 0
