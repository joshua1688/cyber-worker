"""语音播报服务：合成进程的开关、排队只念最新一句、程序包核对。合成换成假进程，不真跑模型。"""
import hashlib
import threading
import time
import zipfile

import pytest

from cyber_worker.engine.ports.tts import Line, VoiceUnavailable
from cyber_worker.infra.speech import voice_service
from cyber_worker.infra.speech.voice_service import VoiceService, unpack

FAKE = '''
import base64, json, sys, time
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    ask = json.loads(line)
    if "line" in ask:
        if ask["line"]["text"] == "坏":
            print(json.dumps({"error": "x"}), flush=True)
            continue
        for c in ask["line"]["text"]:
            print(json.dumps({"pcm": base64.b64encode(c.encode()).decode()}), flush=True)
        print(json.dumps({"end": True}), flush=True)
    if "lines" not in ask:
        continue
    ask = ask["lines"][0]
    if ask["text"] == "死": sys.exit(1)
    time.sleep(0.3 if ask["text"] == "慢" else 0)
    print(json.dumps({"wav": base64.b64encode((ask["preset"] + ask["text"]).encode()).decode()}), flush=True)
'''


@pytest.fixture
def service(tmp_path, monkeypatch):
    worker = tmp_path / "fake.py"
    worker.write_text(FAKE, "utf-8")
    monkeypatch.setattr(voice_service, "WORKER", worker)
    monkeypatch.setattr(voice_service, "unpack", lambda folder: folder / "lib")
    s = VoiceService(tmp_path / "models")
    monkeypatch.setattr(s, "available", lambda: True)
    yield s
    s.close()


def test_says_and_keeps_one_process(service):
    assert service.say([Line("好", "甲")]).decode() == "甲好"
    first = service._proc
    service.say([Line("好", "甲")])
    assert service._proc is first


def test_only_the_newest_waiting_line_is_said(service):
    service.say([Line("好", "甲")])
    got = {}
    threads = []
    for text in ("慢", "旧", "新"):
        threads.append(threading.Thread(target=lambda t=text: got.update({t: service.say([Line(t, "")])})))
        threads[-1].start()
        time.sleep(0.05)
    for t in threads:
        t.join(5)
    assert got["慢"] and got["旧"] is None and got["新"].decode() == "新"


def test_dead_process_is_reported_then_restarted(service):
    with pytest.raises(VoiceUnavailable):
        service.say([Line("死", "")])
    assert service.say([Line("好", "")]).decode() == "好"


def test_closes_when_idle(service):
    service.idle = 0.05
    service.say([Line("好", "")])
    deadline = time.time() + 3
    while service._proc is not None and time.time() < deadline:
        time.sleep(0.02)
    assert service._proc is None


def test_not_downloaded_says_where_to_get_it(tmp_path):
    with pytest.raises(VoiceUnavailable, match="功能组件"):
        VoiceService(tmp_path).say([Line("好", "")])


def test_unpack_checks_the_files(tmp_path, monkeypatch):
    wheel = tmp_path / "runtime" / "a.whl"
    wheel.parent.mkdir()
    with zipfile.ZipFile(wheel, "w") as z:
        z.writestr("a/x.py", "1")
    good = hashlib.sha256(wheel.read_bytes()).hexdigest()
    monkeypatch.setattr(voice_service, "WHEELS", (("p", "a.whl", 1, good),))
    assert (unpack(tmp_path) / "a" / "x.py").read_text() == "1"
    monkeypatch.setattr(voice_service, "WHEELS", (("p", "a.whl", 1, "0" * 64),))
    with pytest.raises(VoiceUnavailable):
        unpack(tmp_path)
    assert not wheel.exists()


def test_dialogue_lines_are_all_said_until_interrupted(service):
    service.warm()
    stop, got = threading.Event(), {}
    threads = []
    for text in ("慢", "甲", "乙"):
        threads.append(threading.Thread(target=lambda t=text: got.update({t: service.say([Line(t, "")], stop)})))
        threads[-1].start()
        time.sleep(0.05)
    for t in threads:
        t.join(5)
    assert all(got.values())
    stop.set()
    assert service.say([Line("丙", "")], stop) is None


def test_stream_gives_pieces_and_stays_in_step_after_an_interruption(service):
    stop = threading.Event()
    assert b"".join(service.stream(Line("一二三", ""), stop)).decode() == "一二三"
    first = service._proc
    some = service.stream(Line("四五六", ""), stop)
    next(some)
    stop.set()
    assert list(some) == []
    assert b"".join(service.stream(Line("七", ""), threading.Event())).decode() == "七"
    assert service._proc is first


def test_stream_that_fails_is_reported_then_restarted(service):
    with pytest.raises(VoiceUnavailable):
        list(service.stream(Line("坏", ""), threading.Event()))
    assert list(service.stream(Line("好", ""), threading.Event()))


def test_stream_left_halfway_does_not_block_the_next(service):
    left = service.stream(Line("一二三", ""), threading.Event())
    next(left)
    left.close()
    assert b"".join(service.stream(Line("好", ""), threading.Event())).decode() == "好"
