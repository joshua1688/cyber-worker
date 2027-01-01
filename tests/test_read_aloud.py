"""语音播报：想法变成适合念的话、挑情绪、声音没有这种情绪时怎么退。"""
import pytest

from cyber_worker.engine.ports.tts import Line
from cyber_worker.engine.read_aloud import LONGEST, Piece, by_words, mood_of, script, spoken
from cyber_worker.engine.voice_cast import (
    BY_NAME,
    CALM,
    DEFAULT,
    DEFAULTS,
    FEATURED,
    HAPPY,
    SAD,
    SURPRISED,
    VOICES,
    voice_for,
)


@pytest.mark.parametrize("text, mood", [
    ("先打开微信看看", CALM), ("找到了，就是这一条", HAPPY), ("没找到，再往上翻", SAD), ("咦，页面怎么变了", SURPRISED),
    ("好的😭", SAD), ("好的🎉", HAPPY), ("这就去办！", HAPPY)])
def test_mood_follows_what_happened(text, mood):
    assert mood_of(text) == mood


@pytest.mark.parametrize("text, said", [
    ("一共12个，涨了50%", "一共十二个，涨了百分之五十。"),
    ("往上翻2屏", "往上翻两屏。"),
    ("08:12那条，在2026年", "八点十二分那条，在二零二六年。"),
    ("10086人，打13800138000", "一万零八十六人，打一三八零零一三八零零零。"),
    ("找到了😄一共3.5元", "找到了，一共三点五元。"),
    ("看 https://a.b/c 的 **标题**", "看的标题。"),
    ("用iPhone17", "用iPhone17。"),
    ("😭", ""), ("……", "")])
def test_text_is_made_readable(text, said):
    assert spoken(text) == said


def test_long_text_stops_at_a_sentence():
    got = spoken("这一句大概有十来个字。" * 20)
    assert len(got) <= LONGEST and got.endswith("。")
    assert len(spoken("没有标点" * 60)) <= LONGEST + 1


def test_every_voice_can_say_every_mood():
    assert len(BY_NAME) == len(VOICES) and DEFAULT in BY_NAME
    assert {v.sex for v in VOICES[:FEATURED]} == {"男", "女"}
    for v in VOICES:
        for mood in (CALM, HAPPY, SAD, SURPRISED):
            preset = v.preset(mood)
            assert preset == v.name if not v.moods else preset.split("_")[1] in v.moods


def test_defaults_come_first_in_their_group():
    for sex, name in DEFAULTS.items():
        assert next(v.name for v in VOICES if v.sex == sex) == name == voice_for("", sex).name
    assert voice_for("", "不想说").name == DEFAULT


def test_single_tone_voice_sighs_when_sad():
    plain = next(v for v in VOICES if not v.moods)
    assert script(by_words("没找到😭"), plain) == [Line("[Sigh]没找到。", plain.name)]
    assert script(by_words("没找到😭"), BY_NAME["灵晓声"]) == [Line("没找到。", f"灵晓声_{SAD}")]


def test_a_plain_sentence_keeps_the_everyday_voice():
    said = "四件事都做完了，把两张图和答案一起给你"
    assert by_words(said)[0].mood == CALM  # 换一种语气就是换一套音色，像突然换了个人
    assert by_words(said + "！")[0].mood == HAPPY
    assert by_words("没找到，再往上翻")[0].mood == CALM


@pytest.mark.parametrize("text", ["没找到[捂脸]", "没找到(╥﹏╥)", "没找到😂"])
def test_faces_are_not_read_out(text):
    assert spoken(text) == "没找到。"


def test_laughing_face_laughs():
    assert by_words("又点错了😂") == [Piece("又点错了。", HAPPY, sound="笑")]


def test_abbreviations_are_spelled_out_letter_by_letter():
    from cyber_worker.engine.read_aloud import spoken
    assert spoken("APK 下好了，装进平板") == "A P K下好了，装进平板。"
    assert spoken("把 ICBC 的 APK 装上") == "把I C B C的A P K装上。"
    assert spoken("去 APKPure 看看，用 iPhone 和 OPPO 都行") == "去A P K Pure看看，用iPhone和OPPO都行。"


def test_a_line_of_text_is_read_hang():
    from cyber_worker.engine.read_aloud import spoken
    for line in ("这行字写错了", "上行有个错字", "看上一行", "第3行读到了", "把这几行删掉", "表格有20行",
                 "每行一个名字", "换行再写", "这行的内容"):
        assert "航" in spoken(line) and "行" not in spoken(line), line
    for other in ("这样也行", "正在进行中", "不行就换一个", "一行人出发了", "这行吗", "上行速度", "下行的压力",
                  "三人行", "换行程", "五行缺水", "一路上行驶平稳"):
        assert "航" not in spoken(other), other
