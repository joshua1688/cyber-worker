"""格子：选图题、一张大图切成的十六宫格都认得出；不是格子的不乱认。"""
import numpy as np

from cyber_worker.automation.vision.tiles import find_tiles, numbered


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


def test_grid_words_say_rows_and_columns():
    from cyber_worker.automation.vision.tiles import grid_words
    four = [(c * 100, r * 100, c * 100 + 95, r * 100 + 95) for r in range(4) for c in range(4)]
    three = [(c * 100, r * 100, c * 100 + 95, r * 100 + 95) for r in range(3) for c in range(3)]
    assert grid_words(four) == "4 行 4 列，一共 16 格"  # 4×4 不是九宫格
    assert grid_words(three) == "3 行 3 列，一共 9 格"


def test_one_picture_with_thin_grid_lines_drawn_over_it_is_a_grid():
    """十六宫格只在图上画了细白线（没有露底色的缝）：按等距、贯穿整块的细线也认得出。"""
    rng = np.random.default_rng(3)
    for n, line in ((4, 230), (3, 30)):
        side = 420
        img = np.full((side + 48, side + 48, 3), 240, np.uint8)
        pic = _photo(rng, side, side)
        step = side // n
        for i in range(1, n):
            p = i * step
            pic[p - 1:p + 1] = line
            pic[:, p - 1:p + 1] = line
        img[24:24 + side, 24:24 + side] = pic
        cells = find_tiles(img)
        assert cells is not None and len(cells) == n * n, (n, line, cells and len(cells))
        assert abs(cells[0][2] - cells[0][0] - step) <= step * 0.1


def test_rows_of_flat_bricks_are_not_called_a_picture_grid():
    """打砖块那种一排排纯色砖：认格子时会认出套住一部分的、或者一格里还有砖缝的粗格子，都不算这一块的宫格图。"""
    from cyber_worker.automation.vision.tiles import whole_grid
    rng = np.random.default_rng(3)
    card = _card(3, 6, False, rng)
    assert whole_grid(card, find_tiles(card))  # 选图题：连着题目那一条和按钮也还是宫格
    field = np.zeros((230, 480, 3), np.uint8)
    colours = [(60, 60, 230), (100, 160, 240), (110, 200, 230), (150, 160, 40), (170, 120, 60)]
    for r, (colour, n) in enumerate(zip(colours, (8, 7, 7, 6, 5), strict=True)):
        for k in range(n):
            if r == 4 and k == 2:
                continue  # 最下面一行中间空一格
            y, x = 40 + r * 22, 8 + k * 58
            field[y:y + 18, x:x + 56] = colour
    assert not whole_grid(field, find_tiles(field))
    assert not whole_grid(field, [(8, 128, 122, 146), (66, 128, 180, 146), (124, 128, 238, 146), (182, 128, 296, 146)])
