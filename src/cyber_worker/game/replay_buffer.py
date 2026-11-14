"""经验回放（replay buffer）：每个游戏、每一类玩法一个 JSONL 文件，一行一条转移（transition）。

转移的统一格式：{"s": 状态, "a": 动作, "s2": 下一个状态（结束时可为 null）, "r": 得分变化或 null, "done": 结束没有}
状态和动作的具体内容由 world_model_specs/<玩法>.py 规定。
"""
import json
import threading

from .paths import KNOW

CAPACITY = 5000            # 读的时候只留最近这么多条（世界模型核对一遍要快）


class ReplayBuffer:
    def __init__(self, app, genre):
        self.path = KNOW / f"{app}.{genre}.transitions.jsonl"
        self.lock = threading.Lock()

    def add(self, s, a, s2, r=None, done=False):
        KNOW.mkdir(exist_ok=True)
        line = json.dumps({"s": s, "a": a, "s2": s2, "r": r, "done": bool(done)}, ensure_ascii=False)
        with self.lock, self.path.open("a") as f:
            f.write(line + "\n")

    def load(self, limit=CAPACITY):
        if not self.path.exists():
            return []
        lines = self.path.read_text().splitlines()[-limit:]
        return [json.loads(x) for x in lines if x.strip()]

    def __len__(self):
        return sum(1 for _ in self.path.open()) if self.path.exists() else 0
