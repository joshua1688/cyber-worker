"""本机小模型的架子：文件都在、大小都对才算下好了；缺了就列出来（下载要先问用户）。"""
from cyber_worker.infra import models


def test_a_model_is_ready_only_when_every_file_has_the_right_size(tmp_path):
    shots = models.MODELS["shots"]
    assert [m.key for m in models.missing(tmp_path, ["shots"])] == ["shots"]
    f = tmp_path / "shots" / shots.files[0].name
    f.parent.mkdir()
    f.write_bytes(b"x" * 10)                          # 下到一半
    assert not models.ready(tmp_path, "shots")
    with open(f, "r+b") as h:
        h.truncate(shots.files[0].size)
    assert models.ready(tmp_path, "shots") and models.missing(tmp_path, ["shots"]) == []
    assert models.mb(shots.size) == "30 MB"


def test_the_dino_model_comes_from_modelscope_first_and_is_not_used_before_it_is_downloaded(tmp_path):
    import pytest

    from cyber_worker.engine.ports.embed import EmbedUnavailable
    from cyber_worker.infra.vision.dino import Dino
    m = models.MODELS["dino"]
    assert all(f.urls[0].startswith("https://modelscope.cn/") and len(f.urls) == 3 for f in m.files)
    with pytest.raises(EmbedUnavailable, match="还没下载"):
        Dino(tmp_path / "dino").arrays([])


def test_file_size_unit_follows_the_size():
    from cyber_worker.engine.units import file_size
    assert [file_size(n) for n in (500, 2048, 404 << 20, 3_444_996_474, 1023.7 * (1 << 20), 1016 << 20, 999 << 20, 12 << 30)] == \
        ["500 B", "2 KB", "404 MB", "3.2 GB", "1 GB", "1016 MB", "999 MB", "12 GB"]
