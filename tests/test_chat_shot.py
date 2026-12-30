"""导出聊天截图：照一句话挑哪些、分不清就问、打码、接成长图、放进聊天。"""
import datetime
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from cyber_worker.engine import chat_pick
from cyber_worker.engine.chat_pick import Part
from cyber_worker.studio import chat_shot
from cyber_worker.studio.commands import chat_export

PARTS = [Part(f"e{n}:{side}", 1000.0 * n, f"{side}{n}") for n in range(1, 5) for side in ("you", "it")]


class Says:
    model = "m"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, **kw):
        self.asked.append(messages[-1].content)
        return json.dumps(self.answers.pop(0) if len(self.answers) > 1 else self.answers[0], ensure_ascii=False)


def test_groups_halves_and_ranges_are_read_and_bad_numbers_dropped():
    rows = chat_pick.groups(PARTS)
    assert chat_pick.keys_of(["1-2", "4答", "99", "x"], rows) == ("e1:you", "e1:it", "e2:you", "e2:it", "e4:it")
    assert chat_pick.names_of(("e4:it", "e1:you", "e1:it"), rows) == "1、4答"
    assert chat_pick.keys_of(3, rows) == ("e3:you", "e3:it") and chat_pick.keys_of(None, rows) == ()


def test_the_model_sees_the_last_picture_so_the_next_words_can_adjust_it():
    llm = Says({"keep": ["2"]})
    got = chat_pick.pick(llm, "再去掉清单", PARTS, ("e2:you", "e2:it", "e4:it"), now=datetime.datetime(2026, 12, 27, 15, 0))
    assert got.keep == ("e2:you", "e2:it")
    assert "上一张截图里有：2、4答" in llm.asked[0] and "2026-12-27 星期日" in llm.asked[0]


def test_two_readings_become_a_question_but_one_reading_is_just_taken():
    two = {"keep": [], "question": "哪一次？", "options": [{"title": "爬山", "keep": ["1"]}, {"title": "成都", "keep": ["3"]}]}
    got = chat_pick.pick(Says(two), "出去玩那次", PARTS)
    assert got.question == "哪一次？" and [t for t, _ in got.options] == ["爬山", "成都"] and got.keep == ()
    one = {**two, "options": two["options"][:1], "keep": ["1"]}
    got = chat_pick.pick(Says(one), "爬山", PARTS)
    assert got.question == "" and got.keep == ("e1:you", "e1:it")


def test_earlier_records_are_fetched_only_when_the_model_says_so():
    llm, sizes = Says({"keep": [], "earlier": True}, {"keep": ["1"], "earlier": True}), []

    def load(n):
        sizes.append(n)
        return PARTS, len(sizes) < 2
    assert chat_pick.search(llm, "上个月那段", load, (80, 300, 1000)).keep == ("e1:you", "e1:it")
    assert sizes == [80, 300]


def run(rid, text, note, cards=()):
    data = {"id": rid, "text": text, "note": note, "cards": list(cards), "talk": [], "qr": {"x": 1}, "next": ["再来"]}
    return {"kind": "run", "id": rid, "when": 1.0, "run": data}


CARD = {"kind": "chat_shot", "id": "s1", "pics": [{"image": "2026-12-27/a.png", "store": "captures"}],
        "keys": ["a:you"], "count": 1}


def test_secrets_are_masked_wherever_they_are_but_not_in_file_names():
    number = "6222021234567890128"
    e = chat_shot.for_picture(run("a", f"卡号 {number}", "密码是 hunter22", [
        {"kind": "show", "blocks": [{"type": "text", "text": number}], "pics": [{"image": f"chat/{number}.png"}]}, CARD]))
    assert number not in e["run"]["text"] and "hunter22" not in e["run"]["note"]
    assert e["run"]["cards"] == [{"kind": "show", "blocks": [{"type": "text", "text": chat_shot.MASK}],
                                  "pics": [{"image": f"chat/{number}.png"}]}]
    assert e["run"]["qr"] is None


def test_asking_for_a_picture_is_not_part_of_the_chat_to_pick_from():
    entries = [run("a", "查天气", "多云"), run("b", "截个图", "好了", [CARD]), {"kind": "chat_shot", "id": "c", "card": CARD},
               {"kind": "chat", "id": "d", "when": 2.0, "you": "谢谢", "text": "不客气"}, {"kind": "active", "id": "e"}]
    assert [p.key for p in chat_shot.parts_of(entries)] == ["a:you", "a:it", "d:you", "d:it"]


def shot(tmp_path, monkeypatch, plan):
    """假的后台网页外壳：每一段画成一种灰。"""
    seen = []

    def fake(url, script, wait, path, snap_to="", scale=0):
        q = dict(x.split("=") for x in url.split("?")[1].split("#")[0].split("&"))
        page, piece = int(q["page"]), int(q["piece"])
        seen.append((page, piece))
        cv2.imwrite(snap_to, np.full((10, 6, 3), 10 * page + piece, np.uint8))
        yield {"plan": plan}
        yield {"snapped": snap_to}
    helper = tmp_path / "helper"
    helper.write_text("x")
    monkeypatch.setattr(chat_shot.headless, "run", fake)
    s = chat_shot.ChatShot(lambda: "http://x", tmp_path / "captures", lambda: str(helper), lambda: "dark", lambda: None)
    return s, seen


def test_pieces_are_joined_into_one_tall_picture_and_only_huge_chats_get_a_second(tmp_path, monkeypatch):
    s, seen = shot(tmp_path, monkeypatch, [3, 1])
    pics = s.shoot([run("a", "查天气", "多云")], ["a:you"])
    assert sorted(seen) == [(0, 0), (0, 1), (0, 2), (1, 0)] and len(pics) == 2
    tall = cv2.imread(str(tmp_path / "captures" / pics[0]))
    assert tall.shape[0] == 30 and [int(tall[y, 0, 0]) for y in (5, 15, 25)] == [0, 1, 2]
    assert not list((tmp_path / "captures").glob(".*.png"))


def test_no_helper_says_what_to_do_instead(tmp_path):
    s = chat_shot.ChatShot(lambda: "", tmp_path, lambda: None, lambda: "dark", lambda: None)
    with pytest.raises(ValueError, match="系统自带的截图"):
        s.shoot([run("a", "查天气", "多云")], ["a:you"])


def ctx(entries, llm=None, clicked=False):
    kept, shots = [], []
    live = SimpleNamespace(transcript_page=lambda before, n: (entries, False), keep_entry=kept.append)
    st = SimpleNamespace(live=live, draft_cards=None, app=SimpleNamespace(llm=llm),
                         chat_shot=SimpleNamespace(shoot=lambda rows, keys: shots.append(list(keys)) or ["2026-12-27/n.png"]))
    return SimpleNamespace(st=st, clicked=clicked, request=None), kept, shots


def test_said_to_the_assistant_the_picture_goes_with_its_answer():
    c, kept, shots = ctx([run("a", "查天气", "多云"), run("b", "讲笑话", "哈")], Says({"keep": ["1"]}))
    done = chat_export.export(c, {"what": "天气那段"})
    assert shots == [["a:you", "a:it"]] and done.card["kind"] == "chat_shot" and not kept
    assert "2026-12-27/n.png" in done.say


def test_picked_by_hand_the_picture_is_a_new_entry_in_the_chat():
    c, kept, _ = ctx([run("a", "查天气", "多云")], clicked=True)
    chat_export.export(c, {"keys": ["a:it"]})
    assert kept[0]["kind"] == "chat_shot" and kept[0]["card"]["keys"] == ["a:it"]


def test_unclear_words_export_nothing_and_ask():
    options = [{"title": "多云那次", "keep": ["1"]}, {"title": "晴那次", "keep": ["2"]}]
    c, _, shots = ctx([run("a", "查天气", "多云"), run("b", "看天气", "晴")],
                      Says({"keep": [], "question": "哪天的？", "options": options}))
    done = chat_export.export(c, {"what": "天气"})
    assert not shots and done.card is None and "ask_user" in done.say and "多云那次 / 晴那次" in done.say


def test_without_a_model_it_says_to_tick_by_hand():
    c, _, _ = ctx([run("a", "查天气", "多云")])
    with pytest.raises(ValueError, match="自己勾"):
        chat_export.export(c, {"what": "天气"})


def test_the_assistant_only_has_the_way_that_makes_the_picture():
    from cyber_worker.studio import commands
    names = {name for name, *_ in commands.agent_actions()}
    assert "chat.export" in names and "chat.select" not in names


def test_too_much_for_one_go_is_refused_instead_of_dropping_the_end(tmp_path, monkeypatch):
    s, seen = shot(tmp_path, monkeypatch, [1] * (chat_shot.PAGES_MAX + 1))
    with pytest.raises(ValueError, match="少选几天"):
        s.shoot([run("a", "查天气", "多云")], ["a:you"])
    assert seen == [(0, 0)]


def test_days_picked_far_back_are_still_found():
    rows = [run(f"r{i}", "问", "答") for i in range(1500)]

    def page(before, n):
        end = next((i for i, e in enumerate(rows) if e["id"] == before), len(rows))
        return rows[max(0, end - min(n, 100)):end], end > min(n, 100)
    c, _, shots = ctx([])
    c.st.live.transcript_page = page
    chat_export.export(c, {"keys": ["r3:you"]})
    assert shots == [["r3:you"]]


def test_copy_puts_every_picture_on_the_clipboard(tmp_path):
    folder = tmp_path / "captures" / "2026-12-27"
    folder.mkdir(parents=True)
    names = [f"2026-12-27/{n}.png" for n in "abc"]
    for n in names:
        (tmp_path / "captures" / n).write_bytes(n.encode())
    c, _, _ = ctx([])
    together, single = [], []
    c.st.user_data, c.st.live.clipboard_files, c.st.live.clipboard_image = tmp_path, together.extend, single.append
    c.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(studio=c.st)))
    done = chat_export.shot_copy(c, {"files": names})
    assert [p.name for p in together] == ["a.png", "b.png", "c.png"] and not single and "3 张都复制了" in done.say
    chat_export.shot_copy(c, {"files": names[:1]})
    assert single == [names[0].encode()] and len(together) == 3
    c.st.live.clipboard_files = None
    with pytest.raises(ValueError, match="保存"):
        chat_export.shot_copy(c, {"files": names})


def test_the_writer_gets_the_masked_words_of_the_picked_parts():
    c, _, _ = ctx([run("a", "卡号 6222021234567890128", "记下了" + "长" * 9000), run("b", "没选的", "也没选")])
    got = chat_export.words_of(c, ["a:you", "a:it"])
    assert got.startswith("我：卡号 " + chat_shot.MASK) and "助手：记下了" in got and "没选" not in got
    rows = [run(n, f"问{n}", n * 80) for n in "abc"]
    c2, _, _ = ctx([*rows, run("d", "嗯", "好")])
    keys = [f"{n}:{side}" for n in "abcd" for side in ("you", "it")]
    seen = [chat_export.words_of(c2, keys, v)[3:4] for v in (1, 2, 3, 4)]
    assert seen == ["c", "b", "a", "c"] and "问a" in chat_export.words_of(c2, keys)  # 换一版：每版只看另一件
    assert len(got) < chat_export.WORDS_MAX + 50 and chat_export.words_of(c, ["gone:it"]) == ""
