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
    assert models.mb(shots.size) == "31 MB"
