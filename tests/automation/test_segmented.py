"""分段多连接下载：拼出来的文件和原文件一样；不支持按范围下时退回单连接；停了接着下只补没下完的块；出错重试；服务器嫌忙就少开连接。"""
import http.server
import os
import threading
import time
from typing import ClassVar

import pytest

from cyber_worker.automation.media import segmented
from cyber_worker.automation.media import video_fetch as vf

PROBES = ("bytes=0-0", "bytes=0-63")  # 探有没有 Range、看开头是不是播放列表：不是下内容的分块

DATA = os.urandom(300_000)


class _Ranged(http.server.BaseHTTPRequestHandler):
    """按 Range 给的小服务器：/plain 不支持 Range；/flaky 每块第一次断；/busy 同时超过 2 条连接就回 503。"""
    hits: ClassVar[list] = []
    seen: ClassVar[set] = set()
    live: ClassVar[list] = [0]
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        self.hits.append((self.path, rng))
        if self.path == "/plain" or not rng:
            self.send_response(200)
            self.send_header("Content-Length", str(len(DATA)))
            self.end_headers()
            self.wfile.write(DATA)
            return
        a, _, b = rng.removeprefix("bytes=").partition("-")
        a, b = int(a), int(b) if b else len(DATA) - 1
        if self.path == "/flaky" and a > 0 and (a, b) not in self.seen:
            self.seen.add((a, b))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {a}-{b}/{len(DATA)}")
            self.send_header("Content-Length", str(b - a + 1))
            self.end_headers()
            self.wfile.write(DATA[a:a + 10])  # 只给一点就断
            return
        with self.lock:
            self.live[0] += 1
            many = self.live[0] > 2
        try:
            if self.path == "/busy" and many and a > 0:
                self.send_error(503)
                return
            time.sleep(0.02)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {a}-{b}/{len(DATA)}")
            self.send_header("Content-Length", str(b - a + 1))
            self.end_headers()
            self.wfile.write(DATA[a:b + 1])
        finally:
            with self.lock:
                self.live[0] -= 1


@pytest.fixture
def ranged(monkeypatch):
    monkeypatch.setattr(segmented, "PIECE", 32_000)
    monkeypatch.setattr(segmented, "SPLIT_MIN", 64_000)
    monkeypatch.setattr(segmented, "BACKOFF", 0.01)
    _Ranged.hits, _Ranged.seen = [], set()
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Ranged)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _get(url, path, **kw):
    seen = []
    vf.download_direct(url, path, lambda got, total: seen.append((got, total)))
    return seen


def test_splits_into_pieces_on_several_connections(tmp_path, ranged):
    dest = tmp_path / "v.mp4"
    seen = _get(f"{ranged}/file", dest)
    assert dest.read_bytes() == DATA
    pieces = [r for p, r in _Ranged.hits if r and r not in PROBES]
    assert len(pieces) == -(-len(DATA) // segmented.PIECE)   # 每块一个请求
    assert seen[-1] == (len(DATA), len(DATA))
    assert not (tmp_path / "v.mp4.part").exists() and not (tmp_path / "v.mp4.part.json").exists()


def test_without_range_support_it_downloads_on_one_connection(tmp_path, ranged):
    dest = tmp_path / "v.mp4"
    _get(f"{ranged}/plain", dest)
    assert dest.read_bytes() == DATA


def test_small_files_are_not_split(tmp_path, ranged, monkeypatch):
    monkeypatch.setattr(segmented, "SPLIT_MIN", len(DATA) + 1)
    dest = tmp_path / "v.mp4"
    _get(f"{ranged}/file", dest)
    assert dest.read_bytes() == DATA and not [r for _, r in _Ranged.hits if r and r not in PROBES]


def test_resume_fetches_only_the_missing_pieces(tmp_path, ranged):
    dest = tmp_path / "v.mp4"
    part = tmp_path / "v.mp4.part"
    piece = segmented.PIECE
    count = -(-len(DATA) // piece)
    part.write_bytes(DATA[:piece * 3] + bytes(len(DATA) - piece * 3))   # 前 3 块下好了，后面是空洞
    (tmp_path / "v.mp4.part.json").write_text(f'{{"total": {len(DATA)}, "piece": {piece}, "done": [0, 1, 2]}}')
    _get(f"{ranged}/file", dest)
    assert dest.read_bytes() == DATA
    assert len([r for _, r in _Ranged.hits if r and r not in PROBES]) == count - 3


def test_an_old_single_connection_part_keeps_its_whole_pieces(tmp_path, ranged):
    dest = tmp_path / "v.mp4"
    (tmp_path / "v.mp4.part").write_bytes(DATA[:segmented.PIECE * 2 + 5])
    _get(f"{ranged}/file", dest)
    assert dest.read_bytes() == DATA
    assert len([r for _, r in _Ranged.hits if r and r not in PROBES]) == -(-len(DATA) // segmented.PIECE) - 2


def test_a_piece_that_breaks_is_retried(tmp_path, ranged):
    dest = tmp_path / "v.mp4"
    _get(f"{ranged}/flaky", dest)
    assert dest.read_bytes() == DATA


def test_a_busy_server_gets_fewer_connections(tmp_path, ranged):
    dest = tmp_path / "v.mp4"
    _get(f"{ranged}/busy", dest)
    assert dest.read_bytes() == DATA


def test_progress_never_counts_a_broken_piece(tmp_path, ranged):
    seen = _get(f"{ranged}/flaky", tmp_path / "v.mp4")
    assert all(got <= total for got, total in seen) and seen[-1][0] == len(DATA)


def test_stop_halts_mid_download_and_keeps_finished_pieces(tmp_path, ranged):
    part = tmp_path / "v.part"
    calls = [0]

    def stop():  # 拉了几小块以后叫停
        calls[0] += 1
        return calls[0] > 3
    with pytest.raises(segmented.Stopped):
        segmented.download(f"{ranged}/file", part, {}, segmented.urllib.request.urlopen, stop=stop, connections=1)
    assert (tmp_path / "v.part.json").exists()  # 下好的块记下了
    assert segmented.download(f"{ranged}/file", part, {}, segmented.urllib.request.urlopen)  # 接着下完
    assert part.read_bytes() == DATA


def test_model_mirrors_are_tried_fastest_first(ranged):
    from cyber_worker.infra import models
    dead = "http://127.0.0.1:9/nothing"  # 连不上的地址排到后面，照样留着
    assert models.fastest([dead, f"{ranged}/file"]) == [f"{ranged}/file", dead]
