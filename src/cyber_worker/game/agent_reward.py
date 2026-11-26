"""得分：认分数栏、量这一下得了多少分、复核得分规则、一局的高光"""

import threading
import time

from . import env, hud, reward_spec, view

MEASURED = ("number", "text", "advance")   # measure_reward 真正喂了数据的奖励目标类型（count / bar 还没接）


class RewardMixin:
    """GameAgent 的一部分（mixin）：得分：认分数栏、量这一下得了多少分、复核得分规则、一局的高光"""

    # ---- 分数：HUD 解析（hud.py）在后台跟着整窗画面跑，只认变了的那一行，不挡控制器 ----
    def start_hud(self):
        self.hud = hud.HudReader(self.ocr, skip_box=self.box)
        r = self.hud.locate(self.slow.latest()[0])
        self.say(f"HUD 解析：找到 {len(self.hud.lines)} 行数字，{self.hud.values}")

        def work():
            seen = 0.0
            changed = getattr(self.slow, "changed", None)            # 工作室分来的画面带「哪几块变了」：按区域订阅
            mark = self.slow.change_mark() if changed else 0
            while not getattr(self, "_hud_stop", False):
                f, t = self.slow.newer(seen, timeout=0.5)
                if t <= seen:
                    continue
                seen = t
                if changed and self.hud.lines and not self.hud.need_locate:
                    mark, hit = changed(mark, [(b[0], b[1], b[2] - b[0], b[3] - b[1]) for b in (ln.box for ln in self.hud.lines)])
                    if not hit:                                    # 分数那几行没变：不用再认
                        self.measure_reward(f)
                        continue
                r = self.hud.update(f)
                sc = self.hud.get("score")
                if sc is not None:
                    self.score = sc
                self.measure_reward(f)
        threading.Thread(target=work, daemon=True).start()

    def pick_view(self, rgb, info):
        """游戏画面在哪：模型给大致的框和镜头类型，程序核对、收紧（view.py）。
        固定镜头：原来按均匀背景找到的棋盘落在模型的框里就照旧用（贪吃蛇这类已经验证过）。"""
        self.camera = view.camera_of(info)
        self.llm_box = view.to_px((info.get("view") or {}).get("area"), rgb.shape)
        note = "模型没给框"
        if self.camera == "fixed":
            if self.llm_box is not None:
                big = view.grow(self.llm_box, rgb.shape, 0.08)
                inside = self.box[0] >= big[0] and self.box[1] >= big[1] and self.box[2] <= big[2] and self.box[3] <= big[3]
                if inside and view.area(self.box) >= 0.3 * view.area(self.llm_box):
                    note = "按背景找到的棋盘就在模型的框里"
                else:
                    self.box, self.bg, note = view.refine_fixed(rgb, self.llm_box, env.play_area)
        elif self.llm_box is not None:
            self.box, note = self.llm_box, "卷轴类：先用模型的框，开始后再按画面在动的地方收紧"
        self.say(f"  游戏画面：镜头 {self.camera}，区域 {self.box}（{note}）")

    def measure_reward(self, rgb=None):
        """HUD 读到的数和字 → 奖励规格量一次。累计的事件奖励就是这一局的「进展」，代替原来的得分往下传。"""
        rw = getattr(self, "reward", None)
        if rw is None:
            return
        nums = {}
        texts = [ln.text for ln in self.hud.lines if getattr(ln, "text", None)]
        for t in texts:
            for label, kind, v in hud.parse(t):
                nums[label] = v
                if kind:
                    nums.setdefault(kind, v)
        nums.update(self.hud.values)
        for g in rw.spec:                                  # 选的是「得分」，HUD 里叫 score：对上
            k = hud.kind_of(g["what"]) if g["kind"] == "number" else None
            if k and k in nums:
                nums.setdefault(g["what"], nums[k])
        travel = width = None
        if rgb is not None and any(g["kind"] == "advance" for g in rw.spec):   # 选了「推进」才算里程（每帧一毫秒左右）
            x0, y0, x1, y1 = self.box
            if not hasattr(self, "odo"):
                self.odo = reward_spec.Odometer()
            travel, width = self.odo.update(rgb[y0:y1, x0:x1]), x1 - x0
        _, _, end = rw.step(reward_spec.Observation(numbers=nums, texts=texts, t=time.time() - self.round_t0,
                                                    travel=travel, width=width or 0))
        if end:
            self.reward_end = end

    @property
    def gain(self):
        """这一局的进展：奖励规格算的累计事件奖励；规格里没有程序量得到的事件目标（只有 count 等没接数据的），
        或者没有规格，就用 HUD 读到的得分——不然进展永远是 0，字幕和停滞判断都会错。"""
        rw = getattr(self, "reward", None)
        if rw is None or not any(g["kind"] in MEASURED for g in rw.spec):
            return self.score
        return rw.progress

    def review_reward(self):
        """每局结束：经历和「什么算好」对不上，就带着证据再问模型一次。"""
        rw = getattr(self, "reward", None)
        why = rw.review() if rw is not None else None
        if not why or getattr(self, "reward_asked", 0) >= 2:
            return
        self.reward_asked = getattr(self, "reward_asked", 0) + 1
        self.say(f"什么算好对不上：{why}。再问模型")
        self.thinking("reward", True, stop=True)
        try:
            rgb = self.win.grab()
            info, _ = env.observe(rgb, extra=f"上次你选的「什么算好」是：{reward_spec.describe(rw.spec)}。"
                                             f"可是玩下来：{why}。请重新选 good。")
        except Exception as e:
            self.say(f"  再问没成：{e}")
            return
        finally:
            self.thinking("reward", False)
        if getattr(self, "info", None) and info.get("good"):
            self.info = dict(self.info, good=info["good"])
            self.keep_rules(rgb, self.info)          # 改过的「什么算好」也记下：下次开局就按改过的
        self.reward = reward_spec.RewardSpec(info.get("good"))
        self.reward.spec = reward_spec.with_scrolling(self.reward.spec, info)
        self.say(f"  改成：{reward_spec.describe(self.reward.spec)}")

    def round_highlights(self, score):
        """一局打完的高光时刻：差一点破纪录、连着输。然后把这局算进最高分。"""
        b = self.best_so_far
        if b and 0.8 * b <= score < b:
            self.say(f"高光：差一点破纪录 {score:g}（最高 {b:g}）")
        poor = score <= (0.3 * b if b else 0)
        self.poor_rounds = self.poor_rounds + 1 if poor else 0
        if self.poor_rounds >= 2:
            self.say(f"高光：连着输了 {self.poor_rounds} 局")
        self.best_so_far = max(b or 0, score) or None
