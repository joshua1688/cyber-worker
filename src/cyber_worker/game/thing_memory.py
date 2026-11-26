"""跑酷类游戏的东西记忆：碰到什么、后来怎样，攒成「这东西是好是坏」。"""

import time

import cv2
import numpy as np

from .paths import STATE_DB as USER_DB

FG = 60              # 和背景差多少算前景


HARM_COST = {"一碰就死": 100, "掉血": 10, "挡路": 3, "没事": 0}   # 躲不开所有东西时，先保伤害程度高的


class ThingMemory:
    """画面上的东西（记忆窗口那张表）：每种东西按样子分家、带截图记进去；你改的说了算（每秒重读）；
    经验也自己记：从我身上穿过去我没死 = 碰了没事，撞上死了 = 危险。RP_NOMEM=1 时不读不写。"""
    CONTACT_OK = 0.3          # 碰上以后又活了这么久：碰了没事

    def __init__(self, ctl):
        import os
        self.ctl, self.on = ctl, not os.environ.get("RP_NOMEM")
        self.program = getattr(ctl.win, "program", ctl.win.app)
        self.roles, self.told, self.synced = {}, {}, 0.0
        self.written, self.pics = set(), {}         # pics：这一回见到的每种样子的截图（并家时要带上）
        self.pending, self.harmless, self.deaths = {}, {}, {}
        self.last_cands = []
        self.mine = set()                 # 模型认出是「我」的那几种样子
        self.session_sigs, self.frame_sigs = set(), {}

    def book(self):
        if not hasattr(self, "_book"):
            from cyber_worker.engine.things import ThingBook
            from cyber_worker.infra.sqlite.db import connect
            from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
            self._book = ThingBook(SqliteRecordStore(connect(USER_DB), "thing"))
        return self._book

    def look(self, f, b):
        """一个东西长什么样：在地上还是空中、多高多宽（相对我）、色系和对比强弱（相对背景）、8×8 剪影。
        颜色只看色系和对比强弱，不看比背景亮还是暗：夜里整体反色时这个会翻过来，色系和对比强弱不会。"""
        c = self.ctl
        x, y, w, h = b
        grounded = y + h >= c.ground - 0.15 * c.me_h
        hq = max(1, int(round(4 * h / c.me_h)))
        wq = "窄" if w < 0.6 * c.me_h else "中" if w < 1.3 * c.me_h else "宽"
        crop = f[y:y + h, x:x + w].astype(np.int16)
        bg = c.bg if c.bg is not None else crop.reshape(-1, 3)[0]
        fg = np.abs(crop - bg).sum(2) > FG
        if fg.sum() < 4:
            return None
        sil = cv2.resize(fg.astype(np.float32), (8, 8), interpolation=cv2.INTER_AREA) > 0.35
        col = crop[fg].mean(0)
        r, g, bl = col
        mx, mn = max(r, g, bl), min(r, g, bl)
        if mx - mn < 40:
            hue = "灰"
        else:
            hue = "红" if mx == r and g < 0.7 * r else "黄" if mx == r or (mx == g and r > 0.7 * g) else \
                  "绿" if mx == g else "蓝" if bl > 1.2 * r else "紫"
        contrast = "强" if np.abs(col - bg).sum() > 250 else "弱"
        return {"where": "地上" if grounded else "空中", "hq": hq, "wq": wq, "hue": hue, "contrast": contrast,
                "sil": "".join("1" if v else "0" for v in sil.ravel())}

    @staticmethod
    def _parse(sig):
        p = sig.split(":")
        if len(p) != 7 or p[0] != "runner2":
            return None
        return {"where": p[1], "hq": int(p[2][1:]), "wq": p[3], "hue": p[4], "contrast": p[5], "sil": bin(int(p[6], 16))[2:].zfill(64)}

    @staticmethod
    def _same(a, b):
        """是不是同一种：在地上 / 空中一样、色系一样、高矮差不超过一档、剪影差不超过 12 格（每帧位置有细小差别）。"""
        if a["where"] != b["where"] or a["hue"] != b["hue"] or abs(a["hq"] - b["hq"]) > 1:
            return False
        return sum(x != y for x, y in zip(a["sil"], b["sil"])) <= 12

    def sig_of(self, f, b, whole=True):
        """这个东西属于哪一家：和认识的各家比（形状 + 颜色 + 大小），像就是那一家，都不像就是新的一家。"""
        lk = self.look(f, b)
        if lk is None:
            sg = self.coarse(b)
        else:
            best, sg = 99, None
            for k in list(self.roles) + list(self.session_sigs):
                o = self._parse(k)
                if o and self._same(lk, o):
                    d = sum(x != y for x, y in zip(lk["sil"], o["sil"])) + 4 * abs(lk["hq"] - o["hq"])
                    if d < best:
                        best, sg = d, k
            if sg is None:
                sg = f"runner2:{lk['where']}:高{lk['hq']}:{lk['wq']}:{lk['hue']}:{lk['contrast']}:{int(lk['sil'], 2):016x}"
                if whole:                     # 只露出一半的剪影不准：不拿它新开一家，只用来查认识的
                    self.session_sigs.add(sg)
        self.frame_sigs[b] = sg
        return sg

    def coarse(self, b):
        c = self.ctl
        x, y, w, h = b
        grounded = y + h >= c.ground - 0.15 * c.me_h
        return f"runner:{'地上' if grounded else '空中'}:高{max(1, int(round(4 * h / c.me_h)))}"

    def sig(self, b):
        """这一帧已经认过的就用认过的。"""
        return self.frame_sigs.get(b) or self.coarse(b)

    def name(self, sig):
        p = sig.split(":")
        if len(p) >= 6:
            return f"{p[1]}的{p[4]}色东西（高约我的{p[2][1:]}/4，{p[3]}）"
        return f"{p[1]}的东西（高约我的{p[2][1:] if len(p) > 2 else '?'}/4）"

    def judge(self, sig, prior, whole=True):
        """→ (角色, 伤害程度, 确认过没有)。跑酷类撞上就输：挡路的、危险的，没单独记过伤害的都按一碰就死。
        没进全画面的（样子不准）：按同一高度、同在地上 / 空中的那几家里最危险的来。"""
        from cyber_worker.engine.things import ROLE
        r = self.roles.get(sig)
        if r is None and not whole:
            pre = ":".join(sig.split(":")[1:3])                  # 在地上 / 空中 + 高矮一样的那几家
            same = [x for k, x in self.roles.items() if ":".join(k.split(":")[1:3]) == pre]
            if same:
                r = max(same, key=lambda x: HARM_COST.get(self.harm(x), 100) if x["role"] != "none" else -1)
        if r is None:
            role = ROLE.get(prior, "bad")
            return role, ("没事" if role == "none" else "一碰就死"), False
        return r["role"], self.harm(r), r["by"] in ("seen", "user") or r.get("harm_by") in ("seen", "user")

    def harm(self, r):
        if r["role"] in ("bad", "wall", "enemy") and not r.get("harm_by"):
            return "一碰就死"
        return r["harm"]

    def may_try(self, sig):
        """伤害程度低的、没确认过的：每一局每一家最多试一回。"""
        tried = self.__dict__.setdefault("tried", set())
        if sig in tried:
            return sig in getattr(self, "trying_now", set())      # 这一局已经决定试它：同一个东西接着不躲
        tried.add(sig)
        self.__dict__.setdefault("trying_now", set()).add(sig)
        self.ctl.say(f"  试一下：{(self.roles.get(sig) or {}).get('name') or self.name(sig)} 只是猜的、伤害不大，这次不躲，碰碰看")
        return True

    def role(self, sig, prior):
        return self.judge(sig, prior)[0]

    def sync(self, force=False):
        if not self.on:
            return
        if not force:
            self.take_answers()
        if not force and time.time() - self.synced < 1.0:
            return
        self.synced = time.time()
        self.roles = self.book().roles(self.program)
        for sg, r in self.roles.items():
            was = self.told.get(sg)
            if was is not None and was != (r["kind"], r["by"]) and r["by"] == "user":
                self.ctl.say(f"你在记忆里改了：{r['name'] or '这种东西'} → {r['kind']}，马上按新的来")
            self.told[sg] = (r["kind"], r["by"])

    def seen(self, sig, f, b, prior):
        if not self.on or sig in self.written:
            return
        self.written.add(sig)
        if sig not in self.roles:                     # 第一次见：截图，按形状先猜的记进去（标「猜的」），再请模型看
            self.pics[sig] = self.pic(f, b)
            self.book().learn(self.program, sig, by="model", kind=prior, name=self.name(sig), pic=self.pics[sig])
            self.sync(force=True)
            self.ask_llm(sig, f, b)

    def ask_llm(self, sig, f, b):
        """请模型看这种东西：是什么、哪一类、碰了会怎样、有几成把握。后台问（要好几秒），回来了在主线程写进表。"""
        import threading

        from . import llm_label
        self.__dict__.setdefault("answers", [])
        c = self.ctl
        x, y, w, h = b
        me = (c.me_x, c.ground - c.me_h, c.me_x + c.me_w, c.ground)
        desc = self.name(sig).replace("东西", "东西，") + "，从右边朝我过来"
        i = c.a.info or {}
        names = sorted({r.get("name") for r in self.roles.values() if r.get("name") and "东西（" not in r.get("name")})
        ctx = (f"这是跑酷躲避类的游戏（目标：{i.get('goal')}）：我自己一直往前跑，只能跳和蹲，撞上障碍就输了。"
               "地面上起伏的小包、画面上的分数、云和星星这些不会撞死我的，标成空地。\n"
               + (f"这个游戏里已经认识的东西有：{'、'.join(names)}。要是和其中某一种是同一样东西（只是大小、姿势不同），"
                  "what 就用一模一样的名字。\n" if names else ""))

        def work():
            try:
                res, sec = llm_label.ask(f, [(1, (x, y, x + w, y + h), desc)], me, context=ctx, want_harm=True)
            except Exception as e:
                self.answers.append((sig, None, str(e)))
                return
            self.answers.append((sig, res.get(1), sec))
        threading.Thread(target=work, daemon=True).start()

    def note_background(self, f, bgs):
        """程序按「不朝我过来 / 够不着」筛掉的背景（月亮、星星、云）也记进表：按样子分家、带完整的截图、名字写「背景」，
        默认没用的，不问模型（省时间）。半秒整理一次。你改了它，或者真撞上了，就按你的、按经验来。"""
        if not self.on or time.time() - getattr(self, "_bg_t", 0) < 0.5:
            return
        self._bg_t = time.time()
        for b in bgs[:6]:
            if not self.ctl.clean(f, b) or b[0] + b[2] >= f.shape[1] - 25:
                continue
            sig = self.sig_of(f, b, True)
            if sig in self.roles or sig in self.written:
                continue
            self.written.add(sig)
            self.book().learn(self.program, sig, by="model", kind="没用的", harm="没事",
                              name="背景：" + self.name(sig).replace("的", "", 1), pic=self.pic(f, b))
            self.sync(force=True)

    def user_says_danger(self, b):
        """这种样子你（或者亲身经验）定成了要躲的：不管它动不动都躲。"""
        if not self.roles:
            return False
        f = getattr(self.ctl, "_frame", None)
        if f is None:
            return False
        lk = self.look(f, b)
        if lk is None:
            return False
        for k, r in self.roles.items():
            if r["by"] in ("user", "seen") and r["role"] in ("bad", "wall", "enemy"):
                o = self._parse(k)                        # 比「同一家」严：高矮、宽窄都一样，剪影差不超过 6 格（小星星别当成鸟）
                if o and o["where"] == lk["where"] and o["hq"] == lk["hq"] and o["wq"] == lk["wq"] and o["hue"] == lk["hue"] \
                        and sum(x != y for x, y in zip(lk["sil"], o["sil"])) <= 6:
                    return True
        return False

    def same_name(self, sig, what, kind):
        """表里同名、同角色的另一项（的任意一种样子）；没有返回 None。"""
        from cyber_worker.engine.things import ROLE, kind_of
        if not what:
            return None
        avoid = lambda r: r in ("bad", "wall", "enemy")      # 只看「要不要躲」：模型说「障碍」、表里存成「危险」也算同一类
        want = avoid(ROLE.get(kind_of(kind) or "", "bad"))
        where = sig.split(":")[1] if ":" in sig else ""
        for k, r in self.roles.items():                     # 还要在地上 / 空中一样：名字被套错（把鸟叫成仙人掌）也不会并错
            if k != sig and r.get("name") == what and avoid(r["role"]) == want and k.split(":")[1:2] == [where]:
                return k
        return None

    def merge_same_names(self):
        """表里同名、同样「要不要躲」的几项合成一项（你定的、亲身碰过的那一项为主），改一次全跟着改。"""
        from cyber_worker.engine.things import RANK
        avoid = lambda k: k in ("危险", "障碍", "敌人")
        book, groups = self.book(), {}
        for x in book.items(self.program):
            where = x["looks"][0]["sig"].split(":")[1] if x.get("looks") else ""
            groups.setdefault((x.get("name"), avoid(x["kind"]), where), []).append(x)
        n = 0
        for (name, _, _), xs in groups.items():
            if not name or len(xs) < 2:
                continue
            xs.sort(key=lambda x: (-RANK.get(x.get("by"), 0), -len(x.get("looks", []))))
            main = xs[0]["looks"][0]["sig"]
            for x in xs[1:]:
                book.delete(self.program, x["id"])
                for lk in x.get("looks", []):
                    book.learn(self.program, lk["sig"], by="model", family=main, pic=lk.get("pic", ""), name=name)
                n += 1
        if n:
            self.ctl.say(f"  记忆表里同名的 {n} 项并进了各自的那一项")
            self.roles = book.roles(self.program)        # 合并造成的变化不是你改的：直接记下，不提示
            self.told = {k: (r["kind"], r["by"]) for k, r in self.roles.items()}

    def take_answers(self):
        """模型的判断回来了：写进表（标「猜的」，亲身碰过的、你定的不会被它改）。"""
        while getattr(self, "answers", None):
            sig, ans, sec = self.answers.pop(0)
            if ans is None:
                self.ctl.say(f"  问模型没成：{sec}")
                continue
            role, sure, what, kind, harm = ans
            if kind == "我的一部分":                  # 认出来是我自己（跳在半空时）：不是外面的东西，不记，以后也不当候选
                self.mine.add(sig)
                self.ctl.say(f"  模型看了：{self.name(sig)} 是我自己（{what}），不记")
                continue
            family = self.same_name(sig, what, kind)
            if family:                            # 表里已经有同名同类的（「仙人掌」）：这种样子并进那一项，改一次全跟着改
                cur = self.book().find(self.program, sig)
                if cur and cur.get("by") == "model" and len(cur.get("looks", [])) == 1:
                    self.book().delete(self.program, cur["id"])
                self.book().learn(self.program, sig, by="model", kind=kind, name=what, harm=harm,
                                  family=family, pic=self.pics.get(sig, ""))
                self.ctl.say(f"  「{what}」又一种样子，并进表里已有的那一项")
            else:
                self.book().learn(self.program, sig, by="model", kind=kind, name=what or self.name(sig), harm=harm)
            self.ctl.say(f"  模型看了（{sec:.0f} 秒）：{self.name(sig)} 是「{what}」，{kind}，碰了{harm or '?'}（把握 {sure:.0%}）")
            self.sync(force=True)

    def pic(self, f, b):
        import base64
        x, y, w, h = b
        crop = f[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2]
        if crop.size == 0:
            return ""
        k = 36 / max(crop.shape[:2])
        crop = cv2.resize(crop, (max(1, int(crop.shape[1] * k)), max(1, int(crop.shape[0] * k))), interpolation=cv2.INTER_NEAREST)
        ok, png = cv2.imencode(".png", cv2.cvtColor(crop, cv2.COLOR_RGB2BGR))
        return "data:image/png;base64," + base64.b64encode(png.tobytes()).decode() if ok else ""

    def contact(self, cands, me, airborne):
        """这一帧哪些东西和我挨上了（横着叠上、竖着也叠上）；挨上以后又活了一会儿 = 碰了没事。"""
        self.last_cands = cands
        now = time.time()
        if me is not None and me[2] > 1.3 * self.ctl.me_w:
            me = None                     # 我和别的东西连成一块了：看不清谁碰了谁，这一帧不算
        if me is not None:
            mx0, mx1, my0, my1 = me[0], me[0] + self.ctl.me_w, me[1], me[1] + me[3]
            for b in cands:
                x, y, w, h = b
                ox = min(x + w, mx1) - max(x, mx0)
                feet_in = my1 - y                                   # 我的脚踩进它身体里多深
                if ox >= 0.5 * min(w, self.ctl.me_w) and feet_in >= 0.4 * h:   # 真的穿过它（跳过去擦个边不算）
                    self.pending.setdefault(self.sig(b), (now, x + w))   # sig(b)：这一帧 threats 已经认过的
        # 碰上的那个完全从我身后过去了、我还活着，才算碰了没事（输了以后结算画面还在动一会儿，只按时间算会记错）
        for sg, (t, right) in list(self.pending.items()):
            gone = not any(self.sig(b) == sg and b[0] + b[2] >= self.ctl.me_x for b in cands)
            if gone and now - t > self.CONTACT_OK:
                self.harmless[sg] = self.harmless.get(sg, 0) + 1
                del self.pending[sg]

    def died(self):
        """输了：最后挨着我的那种（没有就是离我最近的那个）记一笔危险。"""
        c = self.ctl
        if self.pending:
            sg = max(self.pending, key=lambda k: self.pending[k][0])
        else:                                     # 撞上那一下我和它常常连成一块：看最后几帧里离我最近、竖着和我叠得最多的
            best, sg = -1e9, None
            for f, me, obs, *_ in getattr(c, "trace", [])[-12:]:   # 往前多看几帧：撞上那一下早就连成一块了
                if me is None:
                    continue
                for b in obs:
                    gap = b[0] - (c.me_x + c.me_w)
                    oy = min(b[1] + b[3], me[1] + me[3]) - max(b[1], me[1])
                    score = oy - max(0, gap)                         # 竖着叠得多、离得近的
                    if oy > 0 and gap < 120 and score > best:
                        best, sg = score, self.sig_of(f, b)
            if sg is None:
                return
        self.deaths[sg] = self.deaths.get(sg, 0) + 1
        self.pending.clear()

    def keep_name(self, sg):
        """表里已经有名字（模型起的「仙人掌」、你起的）就不改；没有才用样子的描述。"""
        return "" if (self.roles.get(sg) or {}).get("name") else self.name(sg)

    def flush(self):
        """一局结束写进表：亲身碰过的（seen）。你定过的不会被改，只记一笔对不上。"""
        if not self.on:
            self.harmless, self.deaths = {}, {}
            return
        for sg, n in self.harmless.items():
            had = self.book().find(self.program, sg) or {}
            if had.get("deaths", 0) > 0 and had.get("kind") != "没用的":
                continue                  # 撞死过就是铁证：之后「碰了没事」多半是看错了，不翻过来
            if sg in getattr(self, "tried", set()):
                self.ctl.say(f"  试过了：{self.name(sg)} 碰了没事，原来认错了，改成「没用的」")
            self.book().learn(self.program, sg, by="seen", kind="没用的", name=self.keep_name(sg), touched=n, harm="没事")
        for sg, n in self.deaths.items():
            self.book().learn(self.program, sg, by="seen", kind="危险", name=self.keep_name(sg), touched=n, deaths=n, harm="一碰就死")
        self.tried, self.trying_now = set(), set()
        if self.harmless or self.deaths:
            self.ctl.say("  记进「画面上的东西」：" + "；".join(
                [f"{self.name(sg)} 碰了没事 {n} 回" for sg, n in self.harmless.items()] +
                [f"{self.name(sg)} 撞死 {n} 回" for sg, n in self.deaths.items()]))
        self.harmless, self.deaths = {}, {}
        self.sync(force=True)
