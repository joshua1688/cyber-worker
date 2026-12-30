"""翻相册：先看整屏缩略图再点开，证件不点开。"""
from cyber_worker.adapters.skill_store import SkillStore


def test_browsing_photos_gets_the_grid_first_rules():
    store = SkillStore()
    text = store.layers("打开相册，挑 3 张最好笑的照片给我看")
    assert "不要一张张点开看" in str(text)
    assert "不要一张张点开看" not in str(store.layers("打开计算器算一下 1+1"))
