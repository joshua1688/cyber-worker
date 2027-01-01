"""文件的日常活：压缩包直接读、录音听成字、二维码、拼图、水印、存声音。"""
import wave
import zipfile

import cv2
import numpy as np
import pytest
from PIL import Image

from cyber_worker.automation import archives, file_convert
from cyber_worker.automation.agent.tools import file_kinds
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.engine.planner.tools import read
from cyber_worker.engine.ports.speech import Segment


def _zip(path, names):
    with zipfile.ZipFile(path, "w") as z:
        for n, text in names.items():
            z.writestr(n, text)
    return path


def _sound(path, seconds=1.0):
    t = np.arange(int(16000 * seconds)) / 16000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((np.sin(t * 2000) * 9000).astype(np.int16).tobytes())
    return path


def test_a_file_inside_a_zip_is_read_without_unpacking(tmp_path):
    p = _zip(tmp_path / "资料.zip", {"资料/水电.txt": "水表 1328", "__MACOSX/x": "", "../跑出去.txt": "x"})
    assert archives.listing(p) == [("资料/水电.txt", len("水表 1328".encode()))]
    assert "资料/水电.txt" in file_kinds.packed(p)
    box, name = archives.split(f"{p}/资料/水电.txt")
    with archives.member(box, name) as out:
        assert out.read_text("utf-8") == "水表 1328"
    assert not out.exists() and archives.split(str(tmp_path / "没有.zip/a.txt")) is None


def test_unpacking_and_packing(tmp_path):
    p = _zip(tmp_path / "资料.zip", {"资料/a.txt": "1", "资料/b/c.txt": "2"})
    room, n = archives.unpack(p, tmp_path)
    assert (room.name, n) == ("资料", 2) and (room / "b/c.txt").read_text() == "2"
    again, _ = archives.unpack(p, tmp_path)
    assert again.name == "资料 (2)"  # 不盖掉已经有的
    made = file_convert.convert([room], tmp_path / "打包.zip")
    assert [x for x, _ in archives.listing(made[0])] == ["资料/a.txt", "资料/b/c.txt"]


def test_old_chinese_windows_names_are_readable(tmp_path):
    p = tmp_path / "旧.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("ABCD.txt", "x")
    p.write_bytes(p.read_bytes().replace(b"ABCD", "合同".encode("gb18030")))
    assert archives.listing(p)[0][0] == "合同.txt"


def test_pictures_make_one_board_and_a_watermark(tmp_path):
    files = []
    for i, size in enumerate(((1200, 900), (1200, 900), (900, 1200), (1200, 900))):
        files.append(tmp_path / f"{i}.png")
        Image.new("RGB", size, "teal").save(files[-1])
    board = Image.open(file_convert.convert(files, tmp_path / "拼.jpg", columns=2)[0])
    assert board.width == 2400 and board.height < 2400
    marked = Image.open(file_convert.convert(files[:1], tmp_path / "印.png", mark="仅供租房使用")[0])
    assert marked.size == (1200, 900)
    corners = [marked.crop(b).convert("RGB").getcolors(99999) for b in ((0, 0, 600, 450), (600, 450, 1200, 900))]
    assert all(len(c) > 1 for c in corners)  # 整张都铺到了


def test_sound_is_saved_and_written_down(tmp_path):
    p = _sound(tmp_path / "会.wav")
    assert file_convert.convert([p], tmp_path / "会.m4a")[0].stat().st_size > 1000

    class Speech:
        def available(self):
            return True

        def transcribe(self, samples, rate):
            assert len(samples) == rate
            return [Segment(0.0, 0.5, "定在周日", 1), Segment(65.0, 66.0, "好", 2)]
    note, lines = file_kinds.heard(p, Speech())
    assert "听写" in note and lines == ["0:00 说话人1：定在周日", "1:05 说话人2：好"]
    assert "还没下载" in file_kinds.heard(p, None)[0]


def test_the_code_on_a_picture_is_read_by_the_program():
    code = cv2.resize(cv2.QRCodeEncoder.create().encode("https://example.com/a"), (300, 300), interpolation=cv2.INTER_NEAREST)
    page = np.full((500, 500, 3), 255, np.uint8)
    page[100:400, 100:400] = code[:, :, None]
    assert "https://example.com/a" in file_kinds.codes_in(cv2.imencode(".png", page)[1].tobytes())


def test_what_can_be_made():
    form = read._convert_form
    assert form("convert_files", {"files": ["/a/b.zip"]}, None)["files"] == ["/a/b.zip"]
    with pytest.raises(Rejected, match="后缀"):
        form("convert_files", {"files": ["/a/b.jpg"]}, None)
    assert read.CONVERT_KINDS == file_convert.TARGETS
