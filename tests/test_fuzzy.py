"""模糊找名字：读音、繁简、错字、只说一半、拼音和首字母都对得上；八竿子打不着的不硬凑。"""

from cyber_worker.engine.fuzzy import hint, rank, sure

NAMES = ["肖申克的救赎", "牧神记", "牧神记 第112集", "凡人修仙传", "复仇者联盟", "复仇者联盟4：终局之战",
         "计算器", "微信", "QQ", "网易云音乐", "海贼王"]


def top(query: str) -> str | None:
    one = sure(rank(query, NAMES))
    return one.name if one else None


def test_same_sound_or_traditional_or_typo_finds_the_one():
    assert top("萧申克") == "肖申克的救赎"
    assert top("牧神記") == "牧神记"
    assert top("凡人修先传") == "凡人修仙传"
    assert top("微心") == "微信"


def test_part_of_the_name_pinyin_and_initials():
    assert top("肖申克") == "肖申克的救赎"
    assert top("weixin") == "微信"
    assert top("wangyiyun") == "网易云音乐"
    assert top("msj") == "牧神记"


def test_an_episode_number_is_still_the_same_show():
    assert top("牧神纪") == "牧神记"


def test_two_different_works_are_not_guessed():
    near = rank("复仇者", NAMES)
    assert {m.name for m in near[:2]} == {"复仇者联盟", "复仇者联盟4：终局之战"}
    assert sure(near) is None
    assert "ask_user" in hint("复仇者", near)


def test_unrelated_words_match_nothing():
    for q in ["红楼梦", "abc", "的", "天气"]:
        assert rank(q, NAMES) == []
    assert hint("红楼梦", []) == ""
