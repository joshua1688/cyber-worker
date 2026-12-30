"""闲聊认视频：名字按先后往后加（前缀不变），简介只给和这句对得上的几个。"""
import json
import os

import pytest

from cyber_worker.studio.wiring import video_index


@pytest.fixture
def root(tmp_path):
    for i, (name, about) in enumerate([("海边露营", "两个人在海边搭帐篷，半夜下起了大雨"), ("修自行车", "教怎么换内胎和调刹车"),
                                       ("家常红烧肉", "先炒糖色再小火炖一小时"), ("猫咪日常", "橘猫抢了主人的鱼")]):
        add(tmp_path, name, about, 1000 + i)
    return tmp_path


def add(root, name, about, at):
    (root / name).mkdir()
    (root / name / "summary.json").write_text(json.dumps({"overall": about}, ensure_ascii=False))
    (root / name / "brief.json").write_text("{}")
    os.utime(root / name / "brief.json", (at, at))


def test_a_new_video_only_adds_to_the_end(root):
    before = video_index.names(root)
    add(root, "新的一个", "刚分析完", 2000)
    assert video_index.names(root) == (*before, "新的一个") and before[0] == "海边露营"


@pytest.mark.parametrize(("said", "name"), [("那个换内胎的讲了什么", "修自行车"),
                                          ("帐篷半夜漏雨那段", "海边露营"), ("橘猫后来怎么了", "猫咪日常")])
def test_the_one_meant_comes_with_what_it_is_about(root, said, name):
    assert video_index.related(root, said)[0].startswith(f"{name}：")


@pytest.mark.parametrize("said", ["你吃饭了吗", "在干嘛", "怎么说呢", "今天好累"])
def test_small_talk_brings_nothing(root, said):
    assert video_index.related(root, said) == ()


def test_the_one_just_talked_about_always_comes(root):
    got = video_index.related(root, "他为什么这么做", root / "家常红烧肉")
    assert len(got) == 1 and got[0].startswith("家常红烧肉（刚才在聊的就是这个）")
