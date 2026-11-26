"""说话人的叫法：量音高、按音高补「男」「女」、重名有画面特征就补特征，没有就用同一个叫法。"""
import numpy as np

from cyber_worker.engine import speaker_fix
from cyber_worker.infra.speech.pitch import pitch_of


def tone(hz, seconds=1.0, rate=16000):
    t = np.arange(int(seconds * rate)) / rate
    return (0.3 * np.sin(2 * np.pi * hz * t) + 0.1 * np.sin(4 * np.pi * hz * t)).astype(np.float32)


def test_pitch_finds_the_fundamental_and_gives_up_on_noise():
    assert abs(pitch_of(tone(120), 16000) - 120) < 4
    assert abs(pitch_of(tone(220), 16000) - 220) < 6
    assert pitch_of(np.random.default_rng(0).normal(0, 0.2, 16000).astype(np.float32), 16000) == 0.0
    assert pitch_of(np.zeros(16000, np.float32), 16000) == 0.0


def test_unnamed_voices_get_a_feature_or_their_voice_and_twins_keep_one_name():
    said = [{"speaker": 1, "pitch": 120.0}, {"speaker": 2, "pitch": 230.0}, {"speaker": 3, "pitch": 160.0},
            {"speaker": 4, "pitch": 110.0}, {"speaker": 5, "pitch": 115.0}]
    names = {"4": "住户", "5": "住户"}
    got = speaker_fix.aliases(names, {1, 2, 3, 4, 5}, speaker_fix.voice_pitch(said), set(), {2: "穿工装的女师傅"})
    assert got["1"] == "男" and got["2"] == "穿工装的女师傅" and "3" not in got     # 音高中间：不写，页面上是「说话人3」
    assert got["4"] == got["5"] == "住户"                                              # 重名、没有画面特征：不加编号
    seen = {4: "戴眼镜", 5: "穿红衣服"}
    got = speaker_fix.aliases(names, {4, 5}, {}, set(), seen)
    assert got == {"4": "住户（戴眼镜）", "5": "住户（穿红衣服）"}
    assert speaker_fix.to_look_at({"1": "张总", "4": "住户", "5": "住户"}, said, set()) == {2, 3, 4, 5}
