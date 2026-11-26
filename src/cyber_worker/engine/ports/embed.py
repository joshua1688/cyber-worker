"""向量接口（embedding）。
图文向量（image-text embedding）：图片和一句话各变成一个向量，向量越接近意思越像（按文字找图、按图找图）。
不关心用的是哪个模型。实现：infra/vision/clip.py（OpenAI CLIP ViT-B/32 压缩版，本机 onnxruntime 跑）。
它只负责把范围缩小（粗筛），是不是要找的那个由大模型核对；分数只看排名，不拿来当「是 / 不是」的门槛。
"""
from __future__ import annotations

from typing import Protocol

import numpy as np


class EmbedUnavailable(RuntimeError):
    """模型用不了（没装、下载不下来）：说清楚原因，调用方退回不用它的找法。"""


class ImageTextEmbedder(Protocol):
    def images(self, pictures: list[bytes]) -> np.ndarray:
        """每张图（jpg / png 字节）一个单位向量：形状 (张数, 维数)。"""

    def text(self, words: str) -> np.ndarray:
        """一句话（英文最准）一个单位向量：形状 (维数,)。"""


class ImageEmbedder(Protocol):
    """图片向量（image embedding）：只看图，内容越像向量越近（同一个东西换了大小、光照、背景也近）。
    实现：infra/vision/dino.py（DINOv3 ViT-S/16）。用来比两块画面是不是同样的内容；不懂文字，小勾、数字的变化看不出。"""

    def arrays(self, pictures: list[np.ndarray]) -> np.ndarray:
        """每张图（BGR 数组，从截图里切出来的一块）一个单位向量：形状 (张数, 维数)。"""

    def images(self, pictures: list[bytes]) -> np.ndarray:
        """每张图（jpg / png 字节）一个单位向量。"""


class TextEmbedder(Protocol):
    """句子向量（text embedding）：意思越接近向量越近。实现：infra/text/bge.py（bge-small-zh 压缩版）。
    同样只做粗筛（按意思从几千条里缩到几条），最后由大模型挑。"""

    def texts(self, words: list[str], query: bool = False) -> np.ndarray:
        """每句一个单位向量：形状 (句数, 维数)。query：拿来搜的那句（检索时问句和文档的说法不同）。"""
