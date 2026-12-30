import json

import numpy as np
from PIL import Image

from cyber_worker.automation.media.cover import first_with_content, has_content, shot_cover


def _img(path, value=None):
    if value is None:
        a = np.random.default_rng(0).integers(0, 255, (36, 64, 3), dtype=np.uint8)
    else:
        a = np.full((36, 64, 3), value, np.uint8)
    Image.fromarray(a).save(path)
    return path


def test_black_and_flat_frames_have_no_content():
    assert not has_content(Image.new("RGB", (64, 36), (5, 5, 5)))
    assert not has_content(Image.new("RGB", (64, 36), (240, 240, 240)))


def test_first_with_content_skips_a_black_opening(tmp_path):
    black, busy = _img(tmp_path / "a.jpg", 0), _img(tmp_path / "b.jpg")
    assert first_with_content([black, busy]) == busy
    assert first_with_content([black]) == black  # 都看不出东西：还是给第一张


def test_shot_cover_takes_the_first_shot_with_a_picture(tmp_path):
    d = tmp_path / "v"
    (d / "shots").mkdir(parents=True)
    _img(d / "shots" / "shot001.jpg", 0)
    _img(d / "shots" / "shot002.jpg")
    shots = [{"image": "x/shot001.jpg"}, {"image": "x/shot002.jpg"}]
    (d / "brief.json").write_text(json.dumps({"shots": shots}), encoding="utf-8")
    assert shot_cover(d) == d / "shots" / "shot002.jpg"
    assert shot_cover(tmp_path / "nothing") is None
