"""接上的模型能不能看图。"""
import cv2
import numpy as np
import pytest

from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable
from cyber_worker.infra.llm import sight


class Model:
    def __init__(self, said):
        self.said = said

    def chat(self, messages, **kw):
        self.image = messages[0].images[0]
        if isinstance(self.said, Exception):
            raise self.said
        return self.said


@pytest.mark.parametrize("said, got", [("红", True), ("红色。", True), ("无", False), ("蓝", False), (LLMError("x", 400), False),
                                       (LLMError("x", 429), None), (LLMUnavailable("断了"), None)])
def test_sees(said, got):
    assert sight.sees(Model(said), pick=lambda names: "红") is got


def test_the_picture_is_a_real_image():
    m = Model("蓝")
    sight.sees(m, pick=lambda names: "蓝")
    img = cv2.imdecode(np.frombuffer(m.image, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape == (sight.SIDE, sight.SIDE, 3) and tuple(img[5, 5][::-1]) == sight.COLORS["蓝"]
