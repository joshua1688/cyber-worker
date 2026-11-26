"""格子：选图题、一张大图切成的十六宫格都认得出；不是格子的不乱认。"""
import numpy as np

from cyber_worker.flow.vision.tiles import find_tiles, numbered


def _photo(rng, h, w):
    """像照片：一片天（颜色一样）+ 一块块有纹理的。"""
    img = rng.integers(40, 220, (h, w, 3), dtype=np.uint8)
    img[: h // 4] = (200, 170, 120)  # 一片天：整行颜色一样，但不是底色
    return img


def _card(n, gap, split, rng, ground=255):
    side = 360
    c = (side - gap * (n - 1)) // n
    side = c * n + gap * (n - 1)
    out = np.full((side + 200, side + 24, 3), ground, np.uint8)
    out[12:100] = (232, 115, 26)  # 题目那一条
    top = 110
    if split:
        out[top:top + side, 12:12 + side] = _photo(rng, side, side)
        for i in range(1, n):
            p = i * (c + gap) - gap
            out[top + p:top + p + gap, 12:12 + side] = ground
            out[top:top + side, 12 + p:12 + p + gap] = ground
    else:
        for r in range(n):
            for k in range(n):
                y, x = top + r * (c + gap), 12 + k * (c + gap)
                out[y:y + c, x:x + c] = _photo(rng, c, c)
    out[-60:-20, -120:-20] = (232, 115, 26)  # 按钮
    return out


def test_grids_of_photos_and_one_photo_cut_into_tiles_are_found():
    rng = np.random.default_rng(1)
    cases = [(3, 6, False, 255), (4, 2, True, 255), (3, 2, True, 255), (4, 4, False, 40), (2, 6, False, 255)]
    for n, gap, split, ground in cases:
        img = _card(n, gap, split, rng, ground)
        cells = find_tiles(img)
        assert cells is not None and len(cells) == n * n, (n, gap, split, ground, cells and len(cells))
        assert cells[0][1] >= 100  # 题目那一条不算一排格子
    assert numbered(img, cells).shape == img.shape


def test_a_plain_photo_or_a_page_of_text_is_not_a_grid():
    rng = np.random.default_rng(2)
    assert find_tiles(rng.integers(0, 255, (300, 300, 3), dtype=np.uint8)) is None
    page = np.full((300, 300, 3), 255, np.uint8)
    page[20:30, 10:290] = 0
    page[60:70, 10:200] = 0
    assert find_tiles(page) is None
