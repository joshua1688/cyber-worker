"""规则：开局问模型怎么玩、按游戏存下学到的规则和记录、修正移动键"""

import json
import time

from . import env, reward_spec

DIRS = ["up", "down", "left", "right"]


KEYSETS = [{"up": "up", "down": "down", "left": "left", "right": "right"}, {"up": "w", "down": "s", "left": "a", "right": "d"}]


class RulesMixin:
    """GameAgent 的一部分（mixin）：规则：开局问模型怎么玩、按游戏存下学到的规则和记录、修正移动键"""

    # ---- 开局：模型观察 ----
    def open(self):
        rgb = self.win.grab()
        self.box, self.bg = env.play_area(rgb)
        self.say(f"游戏区域 {self.box}")
        info = self.known_rules(rgb)
        if info:
            goal = info.get("goal")  # 存下的开局观察可能没写目标：不写「目标：None」
            self.say(f"记得这个游戏怎么玩：{info.get('genre')}，目标：{goal}" if goal else "记得这个游戏怎么玩")
        else:
            self.say("开局：请模型看懂玩法")
            self.thinking("open", True, stop=True)
            try:
                info, sec = env.observe(rgb)
            finally:
                self.thinking("open", False)
            self.say(f"模型观察（{sec:.1f} 秒）：{info.get('type')}，玩法={info.get('genre')}，实时={info.get('realtime')}，目标：{info.get('goal')}")
            self.keep_rules(rgb, info)
        self.info = info
        self.reward = reward_spec.RewardSpec(info.get("good"))
        self.reward.spec = reward_spec.with_scrolling(self.reward.spec, info)
        self.round_t0 = time.time()
        self.pick_view(rgb, info)
        self.say(f"  什么算好：{reward_spec.describe(self.reward.spec)}")
        mk = info.get("move_keys") or {}
        self.say(f"  它说移动键：{mk}，其他键：{info.get('other_keys')}")
        self.restart_key = ((info.get("other_keys") or {}).get("重来") or "r").lower()
        cands = ([mk] if all(mk.get(d) for d in DIRS) else []) + KEYSETS
        return cands

    # ---- 开局看懂的玩法（类型、键、目标、什么算得分）：存进这个游戏的记忆，下次不用再等模型 ----
    def rules_file(self):
        from .paths import KNOW
        return KNOW / f"{self.win.program}.observe.json"   # 以游戏名开头：记忆窗口「删除」时一起进回收站

    def known_rules(self, rgb):
        """上次看懂的玩法；窗口大小变了（区域、格子跟着变）或读不出来就当没有。"""
        try:
            got = json.loads(self.rules_file().read_text())
        except (OSError, ValueError):
            return None
        info = got.get("info") or {}
        if got.get("size") != list(rgb.shape[:2]) or not info.get("genre"):
            return None
        return got["info"]

    def keep_rules(self, rgb, info):
        if not info.get("genre"):
            return                                   # 模型没答出来：不存，下次再问
        f = self.rules_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"size": list(rgb.shape[:2]), "info": info}, ensure_ascii=False, indent=1))

    # 这个游戏的纪录（最高分、一局最久、最多连拿、玩过几局）：和玩法存在一起，记忆窗口里那个游戏的「纪录」一组，一样一行
    def kept_best(self):
        """以前存下的最高分（画面上没有「最高」时用）。"""
        try:
            return (json.loads(self.rules_file().read_text()).get("records") or {}).get("best", {}).get("v")
        except (OSError, ValueError, AttributeError):
            return None

    def keep_records(self, **new):
        """new：纪录名 → 这局的值。rounds 是累加，别的取大；破了才换日期。"""
        f = self.rules_file()
        try:
            got = json.loads(f.read_text())
        except (OSError, ValueError):
            return
        recs = got.get("records") or {}
        today = time.strftime("%Y-%m-%d")
        for name, v in new.items():
            old = recs.get(name) or {}
            if name == "rounds":
                recs[name] = {"v": (old.get("v") or 0) + v, "at": today}
            elif v and v > (old.get("v") or 0):
                recs[name] = {"v": v, "at": today}
        f.write_text(json.dumps(got | {"records": recs}, ensure_ascii=False, indent=1))

    def fix_move_keys(self):
        """按键试出来真正管用的那套键，和记下的玩法不一样（模型看说明看错了，比如说成 WASD，其实只认方向键）：
        记下的改成试出来的，下次开局先试对的，不再白白浪费一局。"""
        keys = dict(getattr(self, "keys", None) or {})
        if not keys or (self.info.get("move_keys") or {}) == keys:
            return
        self.say(f"  移动键其实是 {keys}，记下来，下次先试这套")
        self.info["move_keys"] = keys
        f = self.rules_file()
        try:
            got = json.loads(f.read_text())
        except (OSError, ValueError):
            return
        got.setdefault("info", {})["move_keys"] = keys
        f.write_text(json.dumps(got, ensure_ascii=False, indent=1))

    def forget_rules(self):
        """照存的玩法连自己都认不出：多半记错了，删掉，下次重新看。"""
        self.rules_file().unlink(missing_ok=True)
