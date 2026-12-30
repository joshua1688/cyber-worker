from cyber_worker.automation.agent.notice_cards import body_of, needs_snap
from cyber_worker.engine.ports.notify import Notice
from cyber_worker.infra.notify.render import TELEGRAM, sequence

STATS = {"kind": "show", "view": "blocks", "heading": "这周下载", "pics": [], "blocks": [
    {"type": "stat", "title": "视频", "value": "12"},
    {"type": "callout", "tone": "warning", "text": "有 2 个还没分析"}]}
TEXT_ONLY = {"kind": "show", "view": "blocks", "pics": [], "blocks": [{"type": "list", "items": ["甲", "乙"]}]}


def test_only_graphic_cards_are_snapped():
    nested = {"view": "blocks", "blocks": [{"type": "section", "blocks": [{"type": "bars", "bars": []}]}]}
    assert needs_snap(STATS) and needs_snap(nested) and needs_snap({"view": "table"})
    assert not needs_snap(TEXT_ONLY) and not needs_snap({"view": "grid"})


def test_snapped_card_goes_as_picture_then_its_words(tmp_path):
    shot = tmp_path / "card.png"
    shot.write_bytes(b"png")
    body, images, _, _ = body_of("好了", [STATS, TEXT_ONLY], snap=lambda c: str(shot))
    assert images == [str(shot)]
    assert body.index(f"![](<{shot}>)") < body.index("这周下载") < body.index("有 2 个还没分析")
    seq = sequence(Notice("reply", "", body=body.split("\n\n", 1)[1], images=tuple(images)), TELEGRAM)
    assert seq[0] == ("images", [str(shot)]) and "这周下载" in str(seq[1][1])


def test_no_snap_falls_back_to_words():
    body, images, _, _ = body_of("好了", [STATS], snap=lambda c: None)
    assert images == [] and "**12**" in body
    assert body_of("好了", [STATS])[0] == body


def test_no_helper_means_no_snap(tmp_path):
    from cyber_worker.studio.card_snap import CardSnap
    snap = CardSnap("http://127.0.0.1:1", tmp_path, helper=lambda: str(tmp_path / "missing"))
    assert snap(STATS) is None  # 没有后台网页外壳：不截，全写成字


def test_settings_post_pick_and_moments_cards_are_snapped():
    assert needs_snap({"kind": "settings"}) and needs_snap({"kind": "post"}) and needs_snap({"kind": "pick"})
    assert needs_snap({"kind": "moments", "hits": [{}]}) and not needs_snap({"kind": "moments", "hits": []})
    assert not needs_snap({"kind": "video"})


def test_settings_card_gets_an_undo_button_until_undone():
    from cyber_worker.automation.agent.notice_cards import buttons_of
    card = {"kind": "settings", "id": "c7", "undo": True, "rows": []}
    assert buttons_of([card]) == [{"label": "撤销", "reply": "撤销 #c7"}]
    assert buttons_of([{**card, "undone": True}]) == [] and buttons_of([{**card, "undo": False}]) == []


def test_undo_reply_runs_undo_not_the_assistant():
    import time

    from cyber_worker.engine.notify import Bot, Notifier
    from cyber_worker.engine.ports.notify import Inbound

    said, undone, replies = [], [], []

    class Chan:
        two_way, state = True, ("connected", "")

        def reply(self, target, notice):
            replies.append(notice.whole)

        def start(self, on_message):
            pass

        def stop(self):
            pass

    n = Notifier(say=lambda t: (said.append(t) or "r1", False), undo=lambda cid: undone.append(cid) or "撤销了")
    n.put(Bot("b", "tg", Chan(), {"done"}))
    n.heard("b", Inbound("撤销 #c7", "chat1"))
    end = time.monotonic() + 2
    while not replies and time.monotonic() < end:
        time.sleep(0.01)
    assert undone == ["c7"] and said == [] and replies == ["撤销了"]


def test_telegram_sticker_is_webp_and_gif_stays_animation(tmp_path):
    from PIL import Image

    from cyber_worker.infra.notify.http import sticker_upload
    Image.new("RGB", (800, 400), "red").save(tmp_path / "a.png")
    method, field, name, data = sticker_upload(str(tmp_path / "a.png"))
    assert (method, field, name) == ("sendSticker", "sticker", "a.webp")
    with Image.open(__import__("io").BytesIO(data)) as im:
        assert im.format == "WEBP" and max(im.size) == 512
    frames = [Image.new("RGB", (40, 40), c) for c in ("red", "blue")]
    frames[0].save(tmp_path / "b.gif", save_all=True, append_images=frames[1:])
    assert sticker_upload(str(tmp_path / "b.gif"))[0] == "sendAnimation"
    assert sticker_upload(str(tmp_path / "missing.png")) is None
