"""叠字幕图：认出画面里的字幕条、挑字最清楚的一帧、拼图；没字幕时自己写；按引的台词挑句子。"""
import random
from itertools import pairwise

import cv2
import numpy as np
import pytest

from cyber_worker.automation.media import subtitle_stack as mod
from cyber_worker.automation.media.subtitle_stack import Line, best_frame, find_band, pick_lines, stack
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.engine.planner.tools.media import _subtitle_stack_form

H, W = 360, 640


def frame(text_alpha: float = 1.0, sky: bool = False, y: int = 320) -> np.ndarray:
    """深色画面（可以带一大片亮天空），下面一行白字黑边（alpha 越小越淡，像淡入）。"""
    img = np.full((H, W, 3), 60, np.uint8)
    if sky:
        img[:120] = 235
    if text_alpha:
        layer = img.copy()
        cv2.putText(layer, "HELLO WORLD", (200, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 6)
        cv2.putText(layer, "HELLO WORLD", (200, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
        img = cv2.addWeighted(layer, text_alpha, img, 1 - text_alpha, 0)
    return img


def test_the_band_is_found_at_the_bottom_and_bright_sky_is_not_text():
    b = find_band(frame(sky=True))
    assert b is not None and 290 <= b.top <= 305 and 315 <= b.bottom <= 330
    assert find_band(frame(0, sky=True)) is None


def test_the_clearest_frame_wins_over_fading_ones():
    faded, clear = frame(0.5), frame(1.0)
    got, band = best_frame([faded, clear, frame(0)])
    assert got is clear and band is not None


def test_stack_is_the_first_frame_whole_then_one_strip_per_line():
    lines = [Line(0, 1, "a"), Line(1, 2, "b"), Line(2, 3, "c")]
    chosen = [best_frame([frame()]) for _ in lines]
    img, burned, where = stack(chosen, lines)
    top, bottom = where[0]
    assert burned and img.shape[1] == W and where == [(top, bottom)] * 3 and img.shape[0] == bottom + 2 * (bottom - top)
    assert (img[:top] == chosen[0][0][:top]).all()


def test_without_subtitles_the_lines_are_written_on():
    lines = [Line(0, 1, "学无止境"), Line(1, 2, "唯有创无止境")]
    img, burned, where = stack([best_frame([frame(0)]) for _ in lines], lines)
    assert not burned and img.shape[0] == where[0][1] + where[1][1] - where[1][0]
    assert (img[where[0][1]:].min(axis=2) > 200).any()  # 字幕条里有写上去的白字


AUDIO = [{"start": 520.9, "end": 524.4, "text": "没想到还有许多未曾学到的地方。"},
         {"start": 525.0, "end": 526.9, "text": "学无止境是错的，"},
         {"start": 526.9, "end": 528.9, "text": "唯有创无止境，"},
         {"start": 528.9, "end": 531.3, "text": "意之学始终是学生，"},
         {"start": 531.3, "end": 534.6, "text": "但是只要创造一招便是宗师。"},
         {"start": 534.6, "end": 536.1, "text": "我请国师来，"}]


def test_quoted_lines_take_everything_between_the_first_and_last_match():
    got = pick_lines(AUDIO, 526, 528, "学无止境是错的，只有创无止境；创造一招便是宗师")
    assert [ln.text for ln in got] == ["学无止境是错的", "唯有创无止境", "意之学始终是学生", "但是只要创造一招便是宗师"]


def test_without_a_quote_the_lines_overlapping_the_time_are_used():
    assert [ln.text for ln in pick_lines(AUDIO, 527.5, None)] == ["唯有创无止境"]
    assert pick_lines(AUDIO, 900, 910, "学无止境") == []  # 时间对不上：不去别处乱找


def test_form_turns_times_into_seconds_and_needs_a_time_or_a_quote():
    assert _subtitle_stack_form("subtitle_stack", {"from": "8:46", "to": "8:48"}, None) == {"from": 526.0, "to": 528.0}
    assert _subtitle_stack_form("subtitle_stack", {"said": "学无止境"}, None) == {"said": "学无止境"}
    with pytest.raises(Rejected):
        _subtitle_stack_form("subtitle_stack", {}, None)
    with pytest.raises(Rejected):
        _subtitle_stack_form("subtitle_stack", {"from": "很久以前"}, None)


WORDS = ["FIRST LINE", "SECOND ONE", "THIRD WORDS", "FOURTH PART", "FIFTH THING", "SIXTH TOPIC"]


def written(img: np.ndarray, text: str, y: int, size: float = 1.0, color=(255, 255, 255)) -> None:
    w = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, size, 3)[0][0]
    for ink, thick in (((0, 0, 0), 9), (color, 3)):
        cv2.putText(img, text, ((W - w) // 2, y), cv2.FONT_HERSHEY_SIMPLEX, size, ink, thick)


def film(monkeypatch, title_y: int | None, subtitle, sub_y: int = 335, seconds: float = 60.0):
    """假视频：一直挂着大标题（title_y），subtitle(t) 是那一刻的字幕。"""
    from cyber_worker.automation.media import subtitle_stack as mod

    def at(t: float) -> np.ndarray:
        img = np.full((H, W, 3), 60 + int(t) % 7, np.uint8)
        if title_y is not None:
            written(img, "A BIG TITLE", title_y, 2.2, (255, 220, 40))
        if text := subtitle(t):
            written(img, text, sub_y)
        return img
    monkeypatch.setattr(mod, "grab", lambda video, times: [at(t) for t in times])
    monkeypatch.setattr(mod, "length_of", lambda video: seconds)
    monkeypatch.setattr(mod, "read_strips", lambda chosen, where: ["" for _ in chosen])
    return mod


STRIP = 34  # 假字幕一条大约这么高


def shown(img: np.ndarray, n: int) -> list[np.ndarray]:
    """第一张整画面下面的那几条。"""
    tail = img[len(img) - n * STRIP:]
    return np.split(tail, n)


@pytest.mark.parametrize("title_y", [70, 180, 270])
def test_a_title_that_never_goes_away_is_not_the_subtitle(monkeypatch, tmp_path, title_y):
    mod = film(monkeypatch, title_y, lambda t: WORDS[int(t // 2) % len(WORDS)])
    got = mod.make("v", tmp_path / "o.png", [Line(i * 2, i * 2 + 1.9, w) for i, w in enumerate(WORDS[:3])])
    img = cv2.cvtColor(cv2.imread(got["path"]), cv2.COLOR_BGR2RGB)
    strips = shown(img, 2)
    assert got["burned"] and got["lines"] == 3 and got["h"] < H + 2 * 50
    assert not any(((s[..., 0] > 200) & (s[..., 2] < 90)).any() for s in strips)  # 没有标题的黄字
    assert all((s.min(axis=2) > 220).sum() > 300 for s in strips) and np.abs(strips[0].astype(int) - strips[1]).max() > 100


def test_one_line_is_enough_to_tell_the_title_from_the_subtitle(monkeypatch, tmp_path):
    mod = film(monkeypatch, 180, lambda t: WORDS[int(t // 2) % len(WORDS)])
    fixed = mod.lasting_text(mod.grab("v", mod.probe_times(60)))
    band = mod.choose([mod.grab("v", [0.5, 1.0])], mod.shared_band([mod.grab("v", [0.5, 1.0])], fixed), fixed)[0][1]
    assert band is not None and band.top > 290


def test_only_a_title_means_the_lines_are_written_on(monkeypatch, tmp_path):
    mod = film(monkeypatch, 180, lambda t: "")
    got = mod.make("v", tmp_path / "o.png", [Line(0, 2, "第一句"), Line(2, 4, "第二句")])
    assert not got["burned"] and got["h"] < H + 60


def test_one_subtitle_over_two_lines_is_shown_once(monkeypatch, tmp_path):
    mod = film(monkeypatch, 70, lambda t: WORDS[0] if t < 4 else WORDS[int(t // 3) % len(WORDS)])
    got = mod.make("v", tmp_path / "o.png", [Line(0, 1.9, "前半"), Line(2, 3.9, "后半"), Line(6, 8, "下一句")])
    assert got["lines"] == 2 and got["texts"] == ["前半 后半", "下一句"]


def test_a_line_over_two_subtitles_does_not_lose_the_first(monkeypatch, tmp_path):
    """第二句说的时候换了一次字幕，后一条接着管第三句：两条都在。"""
    def subtitle(t: float) -> str:
        return WORDS[0] if t < 2 else "TWO" if t < 3 else "THIRD WORDS LONG" if t < 6 else WORDS[int(t // 3) % 6]
    mod = film(monkeypatch, 70, subtitle)
    got = mod.make("v", tmp_path / "o.png", [Line(0, 1.9, "一"), Line(2, 4, "二"), Line(4, 6, "三")])
    assert got["lines"] == 3


def test_a_watermark_that_comes_and_goes_does_not_move_the_strip(monkeypatch, tmp_path):
    mod = film(monkeypatch, None, lambda t: WORDS[int(t // 2) % len(WORDS)])
    plain = mod.grab

    def marked(video, times):
        frames = plain(video, times)
        for t, f in zip(times, frames, strict=True):
            if 2 <= t < 4:
                f[290:] = 60  # 这一句没有字幕，只有上面冒出来的水印
                written(f, "WATERMARK", 40)
        return frames
    monkeypatch.setattr(mod, "grab", marked)
    got = mod.make("v", tmp_path / "o.png", [Line(i * 2, i * 2 + 1.9, w) for i, w in enumerate(WORDS[:3])])
    assert got["burned"] and got["h"] < H + 2 * 70


def gaps(img: np.ndarray, start: int) -> list[int]:
    """成品图上从 start 往下，上下两行白字之间各空多少。"""
    on = np.flatnonzero((img[start:].min(axis=2) > 200).sum(axis=1) > 3)
    return [int(b - a - 1) for a, b in pairwise(on) if b - a > 4]


def blocks(monkeypatch, rows_of, sub_y: int = 300, tall: int = 24):
    """字幕用一样高的方块当字：rows_of(t) 说这一刻有几行，第二行紧跟在下面。"""
    from cyber_worker.automation.media import subtitle_stack as mod

    def at(t: float) -> np.ndarray:
        img = np.full((H, W, 3), 60, np.uint8)
        for n in range(rows_of(t)):
            y = sub_y + n * (tall + 6)
            dice = random.Random(int(t // 2) * 10 + n)
            for x in sorted(dice.sample(range(180 + int(t // 2) * 4 % 12, 460, 12), 10)):
                cv2.rectangle(img, (x - 3, y - 3), (x + 7, y + tall + 2), (0, 0, 0), -1)
                cv2.rectangle(img, (x, y), (x + 4, y + tall - 1), (255, 255, 255), -1)
        return img
    monkeypatch.setattr(mod, "grab", lambda video, times: [at(t) for t in times])
    monkeypatch.setattr(mod, "length_of", lambda video: 60.0)
    monkeypatch.setattr(mod, "read_strips", lambda chosen, where: ["" for _ in chosen])
    return mod


def test_subtitles_are_evenly_spaced_by_the_height_of_the_words(monkeypatch, tmp_path):
    mod = blocks(monkeypatch, lambda t: 1)
    got = mod.make("v", tmp_path / "o.png", [Line(i * 2, i * 2 + 1.9, str(i)) for i in range(4)])
    between = gaps(cv2.imread(got["path"]), 280)
    assert got["burned"] and len(between) == 3 and max(between) - min(between) <= 1
    assert abs(between[0] - 24 * mod.ROOM) <= 3


def test_one_and_two_row_subtitles_leave_the_same_room(monkeypatch, tmp_path):
    mod = blocks(monkeypatch, lambda t: 2 if 2 <= t < 4 else 1, sub_y=290)
    got = mod.make("v", tmp_path / "o.png", [Line(i * 2, i * 2 + 1.9, str(i)) for i in range(3)])
    before, inside, after = gaps(cv2.imread(got["path"]), 270)
    assert abs(before - after) <= 2 and inside == 6


def test_a_second_row_cut_by_the_frame_still_gets_its_room(monkeypatch, tmp_path):
    mod = blocks(monkeypatch, lambda t: 2 if 2 <= t < 4 else 1, sub_y=314)
    got = mod.make("v", tmp_path / "o.png", [Line(i * 2, i * 2 + 1.9, str(i)) for i in range(3)])
    before, _, after = gaps(cv2.imread(got["path"]), 290)
    assert abs(before - after) <= 2


def test_written_lines_are_evenly_spaced_too():
    lines = [Line(0, 1, "学无止境"), Line(1, 2, "国国国国"), Line(2, 3, "唯有创无止境")]
    img, burned, where = stack([(frame(0), None) for _ in lines], lines)
    assert not burned and len({b - a for a, b in where}) == 1 and img.shape[0] == where[0][1] + 2 * (where[0][1] - where[0][0])


def test_marks_near_the_top_corners_are_not_subtitles():
    img = frame(0)
    for x in (20, 470):
        cv2.putText(img, "SITE.COM", (x, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 6)
        cv2.putText(img, "SITE.COM", (x, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    assert find_band(img) is None
    written(img, "ON TOP", 60)
    assert find_band(img) is not None


def drifting(monkeypatch, subtitle) -> None:
    """60 秒的视频：网址水印每 5 秒换个地方，有时飘到最下面；subtitle(t) 是那时的字幕。"""
    spots = [(60, 60), (380, 330), (90, 310), (400, 90), (300, 340), (120, 200)]

    def at(t: float) -> np.ndarray:
        img = np.full((H, W, 3), 60, np.uint8)
        x, y = spots[int(t // 5) % len(spots)]
        for color, thick in (((0, 0, 0), 4), ((255, 255, 255), 1)):
            cv2.putText(img, "site-abc.tv", (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, thick)
        if text := subtitle(t):
            written(img, text, 335)
        return img
    monkeypatch.setattr(mod, "grab", lambda video, times: [at(t) for t in times])
    monkeypatch.setattr(mod, "length_of", lambda video: 60.0)
    monkeypatch.setattr(mod, "read_strips", lambda chosen, where: ["" for _ in chosen])


def test_a_drifting_watermark_is_not_the_subtitle(monkeypatch, tmp_path):
    drifting(monkeypatch, lambda t: "")
    got = mod.make("v", tmp_path / "a.jpg", [Line(5, 9, "one"), Line(10, 14, "two"), Line(20, 24, "three")])
    assert got["burned"] is False and got["texts"] == ["one", "two", "three"]


def test_real_subtitles_survive_a_drifting_watermark(monkeypatch, tmp_path):
    words = ["HELLO WORLD", "GOOD MORNING", "BLUE SKY", "LONG ROAD", "WARM TEA"]
    drifting(monkeypatch, lambda t: words[int(t // 3) % 5])
    fixed = mod.lasting_text(mod.grab("v", mod.probe_times(60)))
    assert fixed is not None and len(fixed.marks) == 1
    bands = [mod.find_band(f, fixed) for f in mod.grab("v", mod.probe_times(60))]
    assert all(b is not None and b.top >= 300 and b.bottom <= 340 for b in bands)


def test_the_same_words_said_again_in_the_same_place_are_still_subtitles(monkeypatch, tmp_path):
    film(monkeypatch, None, lambda t: "RIGHT OK" if int(t // 5) % 3 == 0 else f"LINE NUMBER {int(t // 5)}")
    fixed = mod.lasting_text(mod.grab("v", mod.probe_times(60)))
    assert fixed is None or not fixed.marks
