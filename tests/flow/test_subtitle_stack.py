"""叠字幕图：认出画面里的字幕条、挑字最清楚的一帧、拼图；没字幕时自己写；按引的台词挑句子。"""
import cv2
import numpy as np
import pytest

from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.engine.planner.tools.media import _subtitle_stack_form
from cyber_worker.flow.media.subtitle_stack import Line, best_frame, find_band, pick_lines, stack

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
    img, burned = stack(chosen, lines)
    strip = chosen[0][1].bottom - chosen[0][1].top
    assert burned and img.shape[1] == W and H + 2 * strip < img.shape[0] < H + 2 * (strip + 20)


def test_without_subtitles_the_lines_are_written_on():
    lines = [Line(0, 1, "学无止境"), Line(1, 2, "唯有创无止境")]
    img, burned = stack([best_frame([frame(0)]) for _ in lines], lines)
    assert not burned and img.shape[0] == H + (H - int(H * 0.9))
    assert (img[H:].min(axis=2) > 200).any()  # 字幕条里有写上去的白字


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
