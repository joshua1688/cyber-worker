"""每件事开头都一样的那段：重启后和上次说话时一样，空闲时变了就提前读好。"""
from dataclasses import replace
from pathlib import Path

from cyber_worker.engine.planner import Situation
from cyber_worker.engine.planner.conversation import static_system
from cyber_worker.studio import spoken_persona
from cyber_worker.studio.wiring.prefix_watch import PrefixWatch

STORED = {"name": "小张", "typeName": "嘴硬", "grit": 8, "xp": 10}
LINE = "你叫「小张」，话很少，做事勤快"


def test_after_a_restart_the_fixed_part_is_the_one_used_before(tmp_path):
    spoken_persona.save(tmp_path, LINE + "\n这次：带粗口", 8, STORED)
    line, grit = spoken_persona.load(tmp_path, {**STORED, "xp": 999, "log": ["+90"], "没见过的": 1})  # 涨修为、记一笔不算改人格
    asked = Situation(task="算一下", persona=LINE + "\n这次：不带粗口", grit=8)
    assert static_system(Situation(task="", persona=line, grit=grit)) == static_system(asked)


def test_a_changed_or_missing_persona_is_not_reused(tmp_path):
    assert spoken_persona.load(tmp_path, STORED) is None
    spoken_persona.save(tmp_path, LINE, 8, STORED)
    assert spoken_persona.load(tmp_path, {**STORED, "grit": 2}) is None and spoken_persona.load(tmp_path, {}) is None
    (tmp_path / spoken_persona.FILE).write_text("坏的")
    assert spoken_persona.load(tmp_path, STORED) is None


def test_reads_ahead_once_when_it_changed_while_idle():
    now, busy, warmed = [Situation(task="", grit=5)], [False], []
    watch = PrefixWatch(lambda: now[0], lambda: busy[0], lambda: warmed.append(1))
    assert not watch.look()  # 还没预热过：启动那次管
    watch.note(now[0])
    assert not watch.look() and not watch.look()
    now[0] = replace(now[0], memory=("喜欢爬山",))
    busy[0] = True
    assert not watch.look()  # 正在干活不插进去
    busy[0] = False
    assert not watch.look() and watch.look() and not watch.look()  # 第二眼还是这样才读，读过一次就不再读
    assert warmed == [1]
    now[0] = replace(now[0], task="别的事", screen=(("e1", "按钮"),))  # 每件事不一样的那些不算
    assert not watch.look() and not watch.look()


def test_every_trait_the_page_puts_in_the_line_is_watched():
    """页面那句话多用了一项、这里没跟上：改了人格还拿旧的那句。"""
    import re
    js = (Path(spoken_persona.__file__).parent / "static/assistant/voice.js").read_text(encoding="utf-8")
    body = js.split("export const personaLine")[1].split("\n};")[0]
    used = set(re.findall(r"\bp\.(\w+)", body)) - {"quirks"}  # 口头禅是每次抽的，不在固定那段里
    assert used == set(spoken_persona._USED)
