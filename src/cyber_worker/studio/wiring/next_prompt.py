"""猜用户的下一句接到助手上：用现在的模型问；模型没接、连不上、没答好都当没有。

顺带给模型两样它自己看不到的：助手现在的个性、设置、定时、监控；这件事是不是常做的（数运行记录）。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path

from cyber_worker.engine import routine
from cyber_worker.engine.next_prompt import NextPrompt, predict
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.ports.memory import RecordStore

STATES = {"persona": "个性", "settings": "设置", "schedule": "定时", "monitors": "监控"}
STATE_MAX = 900     # 每样最多给多少字
OFFERED_MAX = 200   # 提过定时的事最多记多少件

Predict = Callable[[tuple, tuple], NextPrompt | None]


def app_now(actions) -> str:
    """助手现在的样子。某一样拿不到就不给那一样。"""
    parts = []
    for key, title in STATES.items():
        with suppress(Exception):
            text = actions.query(key)
            if key == "settings":  # 只留「操作音效 = 开」，编号和快捷键不给：它会照抄
                text = re.sub(r"\w+（([^=]*)）= ", r"\1：", text.split("\n", 1)[0])
            if key == "persona":  # 到头了的写明还能往哪边：只写「不能再高」会被当成不能调
                text = re.sub(r"（(?:9|10)/10）", "（最高一档，只能往低调）", text)
                text = re.sub(r"（[12]/10）", "（最低一档，只能往高调）", text)
            parts.append(f"{title}：{text[:STATE_MAX]}")
    return "\n".join(parts)


def done_before(folder: Path, now: datetime) -> Iterator[tuple[datetime, str]]:
    """最近做成过的事（运行记录，一天一个文件）。"""
    since = f"{now - timedelta(days=routine.WINDOW_DAYS):%Y-%m-%d}"
    for path in sorted(folder.glob("*.jsonl")):
        if path.stem < since:
            continue
        with suppress(OSError):
            for line in path.read_text(encoding="utf-8").splitlines():
                with suppress(ValueError, KeyError, TypeError):
                    row = json.loads(line)
                    if row["status"] == "done":
                        yield datetime.fromisoformat(row["at"]), str(row["text"])


class NextPromptWiring:
    """predict 给 LiveRunner.predict_next；线索真的给用户看了再调 shown：常做的事只提一次定时。"""

    def __init__(self, llm: Callable, live, abilities: Callable[[], tuple[str, ...]], runs: Path,
                 offered: RecordStore | None) -> None:
        self._llm, self._live, self._abilities = llm, live, abilities
        self._runs, self._offered = runs, offered
        self._pending = ""  # 刚猜出来、还没给用户看的那件常做的事

    def predict(self, history: tuple, trace: tuple) -> NextPrompt | None:
        self._pending = ""
        model = self._llm()
        if model is None or not getattr(model, "model", ""):
            return None
        said = history[-1][0] if history else ""
        habit = self._routine(said)
        try:
            got = predict(model, history, trace, self._abilities(), app_now(self._live.actions), habit)
        except (LLMError, LLMUnavailable, LLMTooLong):
            return None
        if got.routine:
            self._pending = said
        return got

    def shown(self) -> None:
        said, self._pending = self._pending, ""
        if said and self._offered is not None:
            self._offered.save([*self._offered.load(), {"text": said}][-OFFERED_MAX:])

    def _routine(self, said: str) -> str:
        if self._offered is not None and any(routine.similar(said, str(x.get("text", ""))) for x in self._offered.load()):
            return ""
        if self._automated(said):
            return ""
        now = datetime.now()
        return routine.describe(said, done_before(self._runs, now), now)

    def _automated(self, said: str) -> bool:
        """已经有同样的定时，或者监控盯的就是话里说的这个（关着的也算：是用户自己关的）。"""
        with suppress(Exception):
            jobs = re.findall(r"^- #\d+「.*?」.*?：(.+)$", self._live.actions.query("schedule"), re.M)
            watched = re.findall(r"^- (.+)：(?:开着|关着)$", self._live.actions.query("monitors"), re.M)
            return any(routine.similar(said, j) for j in jobs) or any(
                len(w) >= routine.KEY_MIN - 1 and w in said for w in watched)
        return False
