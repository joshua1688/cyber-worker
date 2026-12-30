"""发视频时把配好的封面一起传：横的用横版、竖的用竖版；电脑和手机的做法不一样，朋友圈不写。"""
import json

from cyber_worker.engine import review
from cyber_worker.engine.ports.review import ReviewItem


def said(occasion="post", covers=("/v/横.jpg", "/v/竖.jpg"), device=""):
    media = [{"kind": "video", "path": "/v/a.mp4", **({"covers": list(covers)} if covers else {})}]
    meta = {"occasion": occasion, "platform": "抖音", "media": media, "via": "phone" if device else ""}
    item = ReviewItem(1, "", "assistant", "", "", "徒步", meta=json.dumps(meta))
    return review.instruction(item, device)


def test_covers_go_with_the_video():
    on_web = said()
    assert "/v/横.jpg" in on_web and "/v/竖.jpg" in on_web and "choose_file" in on_web
    on_phone = said(device="我的手机")
    assert "/v/竖.jpg" in on_phone and "再用 to_tablet" in on_phone
    assert "封面" not in said(covers=())
    assert "/v/横.jpg" not in said("moments")
