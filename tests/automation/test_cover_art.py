"""封面排版：字大、不挡脸、不出边；画面上满是字的换黑底。"""
import json

import numpy as np
import pytest
from PIL import Image

from cyber_worker.automation.media import cover_art, library
from cyber_worker.automation.media.auto_edit import covers
from cyber_worker.engine.cover_title import CoverTitle

TITLE = CoverTitle(("450亿合同", "要黄了？"), "450亿")


def picture(w=1280, h=720):
    rng = np.random.default_rng(0)
    return Image.fromarray(np.kron(rng.integers(60, 200, (h // 40, w // 40, 3), np.uint8), np.ones((40, 40, 1), np.uint8)))


@pytest.mark.parametrize("size", [cover_art.WIDE, cover_art.TALL])
@pytest.mark.parametrize("face", [(0.42, 0.15, 0.12, 0.3), (0.1, 0.2, 0.12, 0.3), (0.8, 0.1, 0.1, 0.25)])
def test_the_title_stays_inside_and_off_the_face(size, face):
    shot = cover_art.Shot(picture(), (face,))
    file = cover_art._font_file("".join(TITLE.lines))
    rows, box = cover_art.arrange(TITLE, shot, size, file)
    head = cover_art._into(face, box, shot.image.size)
    assert rows
    for r in rows:
        right, bottom = r.x + cover_art._unit(file, r.text) * r.size, r.y + r.size
        assert r.x >= 0 and right <= size[0] + 1 and r.y >= 0 and bottom <= size[1]
        assert r.size >= cover_art.SIZE_MIN * size[1]
        assert cover_art._common(head, (r.x / size[0], r.y / size[1], (right - r.x) / size[0], r.size / size[1])) == 0


def test_burnt_in_subtitles_are_cropped_off():
    shot = cover_art.Shot(picture(), (), ((0.3, 0.88, 0.4, 0.07),))
    assert all((y + h) / 720 <= 0.88 for _, y, _, h in cover_art._boxes(shot, 4 / 3))


def test_a_frame_full_of_text_gets_the_title_on_black():
    shot = cover_art.Shot(picture(), (), ((0.1, 0.1, 0.8, 0.5),))
    img = cover_art.draw(shot, TITLE, cover_art.WIDE)
    assert cover_art.cluttered(shot) and img.size == cover_art.WIDE and max(img.getpixel((2, 2))) < 30
    assert not cover_art.cluttered(cover_art.Shot(picture(), (), ((0.05, 0.2, 0.3, 0.07),)))


def test_a_rare_character_and_no_title_still_draw():
    assert cover_art.draw(cover_art.Shot(picture()), CoverTitle(()), cover_art.TALL).size == cover_art.TALL


def test_covers_are_separate_files_and_redraw_from_the_record(tmp_path):
    frames = [np.asarray(picture())[:, :, ::-1].copy(), np.full((720, 1280, 3), 5, np.uint8)]
    assert covers.make(tmp_path, frames, "徒步", "")
    assert not covers.make(tmp_path / "none", [], "徒步", "")
    video = tmp_path / "徒步.mp4"
    assert len(library.titled_covers(video)) == 2
    with Image.open(library.titled_covers(video)[1]) as im:
        assert im.size == cover_art.TALL
    meta = json.loads((tmp_path / covers.FOLDER / covers.META).read_text())
    assert meta["frames"][0]["file"] == "1.jpg" and covers.current(meta).lines == ("徒步",)
