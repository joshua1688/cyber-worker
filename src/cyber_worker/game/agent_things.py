"""画面上的东西：和用户的记忆表同步、动词、存取"""

import ast
import os
import threading
import time

import cv2

from . import llm_label
from .entity_model import primary
from .paths import STATE_DB as USER_DB


def label_from_experience(k):
    """亲身经历说它是什么：吃了加分 = 奖励；撞了就死 = 危险；走过去被挡住 = 障碍；没事 = 空地。"""
    if k["good"] >= 1 and k["good"] >= k["bad"]:
        return "奖励"
    if k["bad"] >= 1:
        return "敌人" if k.get("moves", 0) >= 2 else "障碍"     # 会动的来伤我 = 危险；不动的（墙）= 障碍，不进去就没事
    if k.get("block", 0) >= 1:
        return "障碍"
    if k["none"] >= 1:
        return "空地"
    return None


POSITIVE = {"奖励", "道具", "补给", "钥匙", "出口"}


class ThingsMixin:
    """GameAgent 的一部分（mixin）：画面上的东西：和用户的记忆表同步、动词、存取"""

    # ---- 记忆：存在项目的 state.db（记忆窗口「学会的本事 › 画面上的东西」），你改的说了算 ----
    def book(self):
        if not hasattr(self, "_book"):
            from cyber_worker.engine.things import ThingBook
            from cyber_worker.infra.sqlite.db import connect
            from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
            self._book = ThingBook(SqliteRecordStore(connect(USER_DB), "thing"))
            self.user_set = set()
        return self._book

    def fill_verbs(self, per):
        """记忆里早就认识、没配动词的东西（以前认的）：后台问一句文字，字幕就能说「吃到苹果」「掉进黑洞」。
        问到的下一次存记忆时一起存，以后不再问；问不到就一直用「碰到」。"""
        missing = {}
        for s, name in per.whats.items():
            if name and s not in per.verbs and not any(w in name for w in ("背景", "文字", "空地")):
                missing.setdefault(name, []).append(s)
        if not missing or os.environ.get("RP_NOMEM"):
            return

        def ask():
            try:
                got = llm_label.verbs_for(self.win.program, list(missing))
            except Exception as e:  # 问不到就用「碰到」，不影响玩
                self.say(f"  配动词没成：{e}")
                return
            for name, verb in got.items():
                for s in missing.get(name, ()):
                    per.verbs[s] = verb
            self.say(f"  配好了动词：{got}")
        threading.Thread(target=ask, daemon=True).start()

    def _apply(self, per, s, r):
        """一种东西照记忆里的类别：good 去拿；wall / bad / enemy 别进；none 当没有。"""
        role = {"good": "good", "none": "none"}.get(r["role"], "bad")
        per.labels[s] = {x: (0.95 if x == role else 0.025) for x in ("good", "bad", "none")}
        per.kinds[s], per.whats[s] = r["detail"] or r["kind"], r["name"]
        if r.get("verb"):
            per.verbs[s] = r["verb"]
        if r["by"] in ("user", "seen"):                  # 人工标注、亲身观测过的是定论，不再问
            per.asked.add(s)
            per.settled.add(s)
        else:                                            # 模型先验：先照着用，这一局见到时再问一次确认
            per.asked.discard(s)
            per.settled.discard(s)
        if r["by"] == "user":
            self.user_set.add(s)
        if r["by"] in ("user", "seen") and r["role"] != "enemy":
            per.fixed[s] = r["role"]                     # 确认过的角色直接决定怎么对待；敌人还要看它怎么动
        else:
            per.fixed.pop(s, None)

    def load(self, per):
        if os.environ.get("RP_NOMEM"):                # 随机换皮测试：每局都是新样子，不读也不写记忆（不然记忆被测试塞满）
            self._seen_roles = {}
            self.say("随机换皮测试：不用记忆")
            return
        roles = self.book().roles(self.win.program)
        self._seen_roles = {}
        if not roles:
            self.say("这个游戏第一次玩，记忆里没有")
            return
        for key, r in roles.items():
            try:
                s = ast.literal_eval(key)
            except (ValueError, SyntaxError):
                continue
            if primary(s) in per.mine or primary(s) == per.me:
                continue                              # 我自己的身子：程序已经知道，不用记忆里的
            if r["memo"]:
                per.cls[s] = dict(r["memo"], seen=0, native=True, _base=dict(r["memo"]))
            self._apply(per, s, r)
            self._seen_roles[key] = (r["kind"], r["by"])
            who = {"user": "你定的", "seen": "亲身碰过", "model": "模型猜的"}[r["by"]]
            self.say(f"记忆里有：{r['name'] or r['kind']} → {r['kind']}（{who}）")

    def sync(self, per):
        """玩的时候你在记忆窗口里改了：马上按新的来（每秒看一次）。"""
        if time.time() - getattr(self, "_synced", 0) < 1.0:
            return
        self._synced = time.time()
        for key, r in self.book().roles(self.win.program).items():
            if r["by"] != "user" or self._seen_roles.get(key) == (r["kind"], r["by"]):
                continue
            try:
                s = ast.literal_eval(key)
            except (ValueError, SyntaxError):
                continue
            self._apply(per, s, r)
            self._seen_roles[key] = (r["kind"], r["by"])
            self.say(f"你在记忆里改了：{r['name'] or '这种东西'} → {r['kind']}，马上按新的来")

    def snap(self, per, g, b):
        """新见到的东西截一张小图（一格大小），存记忆时一起存。"""
        import base64
        pics = self.__dict__.setdefault("pics", {})
        c = self.cell
        for (x, y), s in g.items():
            if s in pics or primary(s) == per.me or primary(s) in per.mine:
                continue
            tile = b[y * c:(y + 1) * c, x * c:(x + 1) * c]
            if tile.shape[0] != c or tile.shape[1] != c:
                continue
            ok, png = cv2.imencode(".png", cv2.cvtColor(cv2.resize(tile, (36, 36), interpolation=cv2.INTER_NEAREST), cv2.COLOR_RGB2BGR))
            if ok:
                pics[s] = "data:image/png;base64," + base64.b64encode(png.tobytes()).decode()

    def save(self, per, quiet=False):
        if os.environ.get("RP_NOMEM"):
            return
        book, n = self.book(), 0
        pics = getattr(self, "pics", {})
        for s, k in per.cls.items():
            if primary(s) in per.mine or primary(s) == per.me:
                continue
            kind = label_from_experience(k)
            said = per.kinds.get(s)
            if kind == "空地" and said in POSITIVE:
                kind = None                               # 碰了当下没事只说明不危险，不说明没用（道具的好处常常是延后的）
            name = per.whats.get(s, "")
            memo = {x: y for x, y in k.items() if x not in ("look", "seen", "native", "_base")}
            new = {x: y - (k.get("_base", {}).get(x, 0)) for x, y in memo.items() if isinstance(y, (int, float))}
            touched = int(round(new.get("good", 0) + new.get("bad", 0) + new.get("none", 0)))
            if kind is not None:
                if s in self.user_set and llm_label.ROLE.get(kind) != llm_label.ROLE.get(said):
                    self.say(f"「{name or said}」你定的是{said}，这次碰的结果像{kind}：按你定的，记一笔对不上")
                elif said and s not in self.user_set and llm_label.ROLE.get(said) != llm_label.ROLE.get(kind):
                    self.say(f"模型说「{name}」是{said}，亲身碰过是{kind}：按亲身的记")
                book.learn(self.win.program, repr(s), by="seen", kind=kind, name=name, pic=pics.get(s, ""), touched=touched,
                           score=new.get("rew", 0), deaths=int(new.get("kill", 0)), memo=memo, verb=per.verbs.get(s, ""))
                k["_base"] = {x: y for x, y in memo.items() if isinstance(y, (int, float))}  # 每局都存：下次只加这之后碰的
                n += 1
            elif said and repr(s) not in getattr(self, "_seen_roles", {}):   # 没碰过、记忆里也没有：先记下模型猜的
                book.learn(self.win.program, repr(s), by="model", kind=said, name=name, pic=pics.get(s, ""), memo=memo,
                           verb=per.verbs.get(s, ""))
                self._seen_roles = getattr(self, "_seen_roles", {}) | {repr(s): (said, "model")}  # 下一局不再重记
                n += 1
        if not quiet:
            self.say(f"记下 {n} 种东西 → 记忆「{self.win.program}」")
