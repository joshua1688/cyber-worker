"""截图上的小东西：勾选圈、灰掉的按钮、标题栏右边的白图标、贴着的图片、状态栏。"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from cyber_worker.automation.io.mac.ax import Spot
from cyber_worker.automation.io.mac.spot_marks import DIMMED, mark_up
from cyber_worker.automation.vision import marks, pickers

K = 2.0


def page(w: int = 570, h: int = 855, grey: int = 255) -> np.ndarray:
    return np.full((int(h * K), int(w * K), 3), grey, np.uint8)


def photo(w: int, h: int) -> np.ndarray:
    rng = np.random.default_rng(3)
    return cv2.resize(rng.integers(0, 200, (6, 6, 3), np.uint8), (int(w * K), int(h * K)), interpolation=cv2.INTER_CUBIC)


def paste(shot: np.ndarray, part: np.ndarray, x: int, y: int) -> None:
    x, y = int(x * K), int(y * K)
    shot[y:y + part.shape[0], x:x + part.shape[1]] = part


def album(ticked: tuple[int, int]) -> np.ndarray:
    shot = page(grey=51)
    for r in range(4):
        for c in range(4):
            paste(shot, photo(140, 140), c * 143, 60 + r * 143)
            at = (int((c * 143 + 127) * K), int((60 + r * 143 + 16) * K))
            if (r, c) == ticked:
                cv2.circle(shot, at, int(9 * K), (96, 192, 7), -1, cv2.LINE_AA)
            else:
                cv2.circle(shot, at, int(8.5 * K), (255, 255, 255), 2, cv2.LINE_AA)
    return shot


def test_tick_boxes_are_told_by_row_and_which_one_is_ticked():
    got = pickers.find(album((0, 1)), K)
    assert got.grid and len(got.items) == 16
    assert [(i.row, i.col) for i in got.items if i.ticked] == [(1, 2)]
    x, y, _ = got.items[0].mark
    assert abs(x - 127) < 2 and abs(y - 76) < 2


def test_a_page_without_tick_boxes_has_none():
    shot = page()
    cv2.circle(shot, (100, 100), 17, (0, 0, 0), 2)
    assert pickers.find(shot, K).items == ()


def button(ground: int, ink: int) -> np.ndarray:
    shot = page(grey=51)
    cv2.rectangle(shot, (1000, 1600), (1100, 1650), (ground,) * 3, -1)
    cv2.putText(shot, "OK", (1025, 1636), cv2.FONT_HERSHEY_SIMPLEX, 1, (ink,) * 3, 3)
    return shot


def test_only_a_greyed_out_button_is_dimmed():
    box = (500.0, 800.0, 50.0, 25.0)
    assert marks.dimmed(button(67, 105), box, K)
    assert not marks.dimmed(button(126, 255), box, K)
    assert not marks.dimmed(page(), box, K)


def test_a_white_glyph_over_a_photo_is_found_on_the_title_row():
    shot = page()
    paste(shot, photo(570, 200), 0, 0)
    cv2.rectangle(shot, (1064, 64), (1096, 90), (255, 255, 255), -1)
    (x, y, w, h), = marks.corner_glyphs(shot, K, 39)
    assert abs(x + w / 2 - 540) < 2 and abs(y + h / 2 - 38.5) < 2


def test_the_status_line_needs_a_clock():
    assert marks.status_line([("15:02", (40, 4, 20, 10))], 855) > 14
    assert marks.status_line([("发表", (40, 4, 20, 10))], 855) == 0
    assert marks.status_line([("15:02", (40, 400, 20, 10))], 855) == 0


def test_words_in_a_picture_become_one_item_and_a_dim_button_says_so():
    shot = button(67, 105)
    paste(shot, photo(110, 110), 30, 140)
    at = (100.0, 50.0, 570.0, 855.0)

    def spot(x, y, w, h, label):
        return Spot((100 + x, 50 + y, w, h), label), label

    found = [spot(40, 4, 20, 10, "15:02"), spot(40, 160, 60, 12, "早八"), spot(40, 180, 60, 12, "大喇叭"),
             spot(500, 800, 50, 25, "完成")]
    labels = [label for _, label in mark_up(found, shot, at, mobile=True)]
    assert labels == ["图片（里面写着：早八 大喇叭）", "完成" + DIMMED]
    on_computer = [label for _, label in mark_up(found, shot, at)]          # 电脑上的窗口也一样标，只是没有状态栏
    assert on_computer == ["15:02", *labels]
    button_in_it = {id(found[1][0])}                                        # 检测模型框出来的是真按钮：不并进图片
    assert "早八" in [label for _, label in mark_up(found, shot, at, button_in_it)]


def test_words_on_a_tile_go_to_the_ring_of_that_tile():
    """选图：图上的字写到那一格的圈上，不单独列（点字会打开大图）。"""
    found = [(Spot((160, 130, 60, 14), "日落"), "日落"), (Spot((20, 830, 40, 14), "预览"), "预览")]
    labels = [label for _, label in mark_up(found, album((0, 0)), (0.0, 0.0, 570.0, 855.0))]
    assert "勾选圈（第 1 行第 2 个，没勾，这一格写着「日落」）" in labels
    assert "日落" not in labels and "预览" in labels


def test_each_row_of_a_list_tells_its_ring_who_it_is():
    """一行行的多选（选文件、选人）：圈上带着这一行的字，字也照样能点。"""
    shot = page()
    for i in range(6):
        cv2.circle(shot, (int(24 * K), int((100 + i * 60) * K)), int(9 * K), (120, 120, 120), 2, cv2.LINE_AA)
    found = [(Spot((60, 153, 60, 14), "张三"), "张三")]
    labels = [label for _, label in mark_up(found, shot, (0.0, 0.0, 570.0, 855.0))]
    assert "勾选圈（第 2 行，没勾，这一行写着「张三」）" in labels and "张三" in labels


def test_which_one_of_a_radio_list_is_picked():
    """单选：选中的那个圈里有个圆点；深浅底色都认得出，没选的不说选了。"""
    for ground, line in ((255, 150), (30, 170)):
        shot = page(grey=ground)
        for i in range(4):
            at = (int(24 * K), int((107 + i * 59) * K))
            cv2.circle(shot, at, int(6.5 * K), (96, 192, 7) if i == 1 else (line,) * 3, 2, cv2.LINE_AA)
        cv2.circle(shot, (int(24 * K), int(166 * K)), int(3.5 * K), (96, 192, 7), -1, cv2.LINE_AA)
        assert [i.row for i in pickers.find(shot, K).items if i.ticked] == [2]


def picker(cols: int, kinds: list[str], *, width: float = 570, grey: int = 51, left: bool = False, ringless: bool = False,
           ticked: int = -1) -> tuple[list[tuple[Spot, str]], np.ndarray]:
    """自造的选择页：几格图、几格视频（写着时长）；圈在左上或右上，有的应用视频格子没有圈。"""
    shot, side, found = page(int(width), 855, grey), width / cols, []
    for i, kind in enumerate(kinds):
        x, y = (i % cols) * side, 70 + (i // cols) * side
        rng = np.random.default_rng(i)
        n = int((side - 2) * K)
        part = cv2.resize(rng.integers(20, 235, (5, 5, 3), np.uint8), (n, n), interpolation=cv2.INTER_CUBIC)
        paste(shot, part, int(x), int(y))
        if kind:
            found.append((Spot((x + side - 46, y + side - 20, 36, 12), kind), kind))
        if kind and ringless:
            continue
        at = (int((x + (16 if left else side - 18)) * K), int((y + 16) * K))
        if i == ticked:
            cv2.circle(shot, at, int(9 * K), (255, 120, 20), -1, cv2.LINE_AA)
        else:
            cv2.circle(shot, at, int(8.5 * K), (255, 255, 255), 2, cv2.LINE_AA)
    return found, shot


def told(*a, **kw) -> list[str]:
    found, shot = picker(*a, **kw)
    return [label for _, label in mark_up(found, shot, (0.0, 0.0, shot.shape[1] / K, 855.0))]


def test_a_picker_with_only_a_few_tiles_tells_video_from_picture():
    video, picture = told(4, ["1:10", ""], ringless=True)
    assert video == "图片（第 1 行第 1 个，视频 1:10，看不出勾没勾，要选就点这一格）"
    assert picture == "勾选圈（第 1 行第 2 个，没看到时长，没勾）"
    assert told(3, ["0:32", ""], width=390, grey=255) == ["勾选圈（第 1 行第 1 个，视频 0:32，没勾）",
                                                          "勾选圈（第 1 行第 2 个，没看到时长，没勾）"]
    assert told(5, [""], width=700, grey=250) == ["勾选圈（第 1 行第 1 个，没勾）"]
    assert told(4, ["12:03", "1:02:33"], width=412, grey=20, left=True)[1] == "勾选圈（第 1 行第 2 个，视频 1:02:33，没勾）"


def test_a_full_picker_tells_every_tile_and_the_ticked_one():
    got = told(4, ["", "0:15", "", "", "", "2:01", "", ""], ticked=1)
    assert "勾选圈（第 1 行第 2 个，视频 0:15，勾上了）" in got and "勾选圈（第 2 行第 2 个，视频 2:01，没勾）" in got
    assert sum("，没看到时长，" in x for x in got) == 6


def test_an_ordinary_page_has_no_tiles():
    shot = page()
    paste(shot, photo(200, 120), 40, 100)
    assert pickers.find(shot, K).items == () and pickers.find(page(), K).items == ()


def rows(states: list[bool], *, square: bool, ground: int, paint: tuple[int, int, int], right: bool = False,
         dot: bool = False) -> np.ndarray:
    """自造的列表：方的 / 圆的框，在行头或行尾，勾上是涂满加对勾，或者圈里一个点。"""
    shot = page(500, 855, ground)
    for i, on in enumerate(states):
        x, y = int((470 if right else 30) * K), int((90 + i * 62) * K)
        r, line = int(10 * K), (140, 140, 140)
        cv2.putText(shot, f"row {i}", (int(80 * K), y + 10), cv2.FONT_HERSHEY_SIMPLEX, 1, (255 - ground,) * 3, 2, cv2.LINE_AA)
        if square:
            cv2.rectangle(shot, (x - r, y - r), (x + r, y + r), paint if on else line, -1 if on else 3, cv2.LINE_AA)
        else:
            cv2.circle(shot, (x, y), r, paint if on else line, -1 if on and not dot else 3, cv2.LINE_AA)
        if on and dot:
            cv2.circle(shot, (x, y), int(5 * K), paint, -1, cv2.LINE_AA)
        elif on:
            cv2.polylines(shot, [np.array([(x - 9, y), (x - 2, y + 7), (x + 10, y - 7)])], False, (255, 255, 255), 4, cv2.LINE_AA)
    return shot


@pytest.mark.parametrize("scale", [2.0, 1.0])
@pytest.mark.parametrize("look", [
    {"square": True, "ground": 255, "paint": (255, 119, 22)},
    {"square": True, "ground": 32, "paint": (248, 180, 138)},
    {"square": False, "ground": 255, "paint": (22, 140, 250), "right": True},
    {"square": False, "ground": 28, "paint": (255, 141, 76), "dot": True},
])
def test_lists_of_any_look_tell_every_row(look, scale):
    states = [False, True, False, True]
    shot = rows(states, **look)
    shot = shot if scale == K else cv2.resize(shot, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    got = pickers.find(shot, scale)
    assert not got.grid and [i.ticked for i in got.items] == states


def test_menu_icons_are_not_tick_boxes():
    """一列一样大的彩色图标：底色各不相同，是菜单。"""
    shot = page(500, 855)
    for i, paint in enumerate([(136, 136, 136), (0, 170, 255), (51, 51, 238), (255, 119, 17)]):
        x, y = int(30 * K), int((90 + i * 56) * K)
        cv2.rectangle(shot, (x - 22, y - 22), (x + 22, y + 22), paint, -1)
        cv2.putText(shot, "GOLF"[i], (x - 10, y + 10), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 3, cv2.LINE_AA)
    assert pickers.find(shot, K).items == ()


def test_a_length_missed_the_first_time_is_read_again_from_the_corner():
    """整页认字漏掉的时长，单独放大再认；还是没有就不说是视频还是图片。"""
    from types import SimpleNamespace
    shot = picker(4, ["0:41", ""])[1]
    sheets = []

    def read(sheet):
        sheets.append(sheet.shape)
        return [SimpleNamespace(text="0：41", x=300, y=20, w=60, h=20)]
    got = [label for _, label in mark_up([], shot, (0.0, 0.0, 570.0, 855.0), read=read)]
    assert got == ["勾选圈（第 1 行第 1 个，视频 0:41，没勾）", "勾选圈（第 1 行第 2 个，没看到时长，没勾）"] and len(sheets) == 1
    assert not any("图片" in label for _, label in mark_up([], shot, (0.0, 0.0, 570.0, 855.0), read=lambda sheet: []))
