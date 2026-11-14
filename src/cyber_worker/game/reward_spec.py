"""奖励规格（reward specification）：「什么算好」。

开局那次观察里，模型和给东西标角色一起，从几种程序量得出来的信号里选（可以几种组合、带比重）；
程序每一步去量，算出这一步的奖励；每局结束用经历核对这个选择，对不上就带着证据再问一次。
和东西的角色一样：模型给先验，经历定结论。

信号（kind）：
  number   画面上某个带名字的数（得分 / 金币 / 关卡 / 血 / 名次 / 对手得分……），dir=up 涨了好，down 降了好
  bar      画面上某根条（血条、进度条），dir 同上                           —— 还没量，先记着
  count    某样东西有几个（砖块、敌人、收集品），dir=down 变少好，up 变多好
  near     我离某样东西多远（出口、终点），越近越好
  on       某样东西在不在某处（箱子在目标点上）                             —— 还没量，先记着
  text     出现某些字，good=true 是好事（过关、赢了），false 是坏事（输了）
  alive    活着的时间
  explore  去过的新地方
  advance  往前推进了多远（横版 / 竖版卷轴：画面跟着我走，背景往后退），dir=right / left / up / down
  none     没有目标（沙盒）：去问用户

两种奖励分开：
  事件奖励（number / count / on / text）：真的发生了一件事，记给刚碰过的东西（物体模型就是靠它认奖励的）。
  引导奖励（near / alive / explore / advance）：每一步一点点，只用来挑路，不记给任何东西
  （不然「活着」会把每一步碰过的东西都当成奖励）。
"""
from dataclasses import dataclass, field

KINDS = ("number", "bar", "count", "near", "on", "text", "alive", "explore", "advance", "none")
EVENT = {"number", "bar", "count", "on", "text"}
NOT_MEASURED = {"bar", "on"}                 # 框架里有，程序还不会量
DEFAULT = [{"kind": "number", "what": "得分", "dir": "up", "weight": 1.0},
           {"kind": "text", "what": "输了", "good": False, "weight": 1.0}]
WIN_WORDS = ("过关", "通关", "胜利", "赢了", "你赢", "完成", "win", "clear")
LOSE_WORDS = ("输了", "失败", "游戏结束", "game over", "lose", "dead")
REVIEW_AFTER = 2                             # 至少玩了这么多局才核对选择

PROMPT_PART = """"good": [{"kind": "number / bar / count / near / on / text / alive / explore / advance / none 选一个",
           "what": "量的是什么：number / bar 照抄画面上那个数或条的名字；count / near / on 写东西的外观（和 things 里的 looks 一致）；text 写那几个字",
           "dir": "number / bar / count 填 up 或 down（涨了好还是降了好）；advance 填 right / left / up / down（往哪边推进）",
           "good": "text 才填：true 出现是好事，false 出现是坏事",
           "weight": "比重，0 到 1，最重要的那个是 1"}]"""
PROMPT_RULE = """good 是「什么算好」：从程序量得出来的几种信号里选，可以选几个。number=画面上某个带名字的数，bar=某根条，
count=某样东西有几个，near=我离某样东西多远（越近越好），on=某样东西在不在某处，text=出现某些字，alive=活得久，
explore=去新地方，advance=往前推进了多远（横版、竖版卷轴游戏：画面跟着我走，往前走得越远越好），none=没有目标。别只看哪个数最显眼：画面上有分数不代表分数就是目标（比如走迷宫，金币只是顺手捡的，
走到出口才算过关）。分清 near 和 on：「我」走到某处、碰到某样东西用 near；on 只用于两样别的东西
（比如箱子推到目标点上），不是「我」。画面或说明里写了过关 / 赢了时会出现的字，也加一项 text。
横版、竖版卷轴游戏（我在一条很长的关卡里往一个方向走，比如平台跳跃、横版跑酷、竖版飞机射击）：主要目标通常是
advance（往前推进），金币这类只是顺手捡的，权重低一些。「时间」要看清：倒计时的剩余时间不是目标，别把它选成 number。
things 里标成「奖励」的东西要和 good 对得上。"""


def parse(raw):
    """模型回的 good → 规格列表。看不懂的项丢掉；一项都没有就用默认（得分涨、别输）。"""
    out = []
    for g in raw if isinstance(raw, list) else []:
        if not isinstance(g, dict) or g.get("kind") not in KINDS:
            continue
        try:
            w = float(g.get("weight", 1) or 0)
        except (TypeError, ValueError):
            w = 1.0
        item = {"kind": g["kind"], "what": str(g.get("what") or "").strip(), "weight": max(0.0, min(1.0, w))}
        if g["kind"] in ("number", "bar", "count"):
            item["dir"] = "down" if str(g.get("dir")).lower() == "down" else "up"
        if g["kind"] == "advance":
            d = str(g.get("dir")).lower()
            item["dir"] = d if d in ("right", "left", "up", "down") else "right"
        if g["kind"] == "text":
            item["good"] = g.get("good") not in (False, "false", "False", 0)
        out.append(item)
    return out or [dict(d) for d in DEFAULT]


def with_scrolling(spec, info):
    """模型自己说是卷轴类（横版 / 竖版射击 / 跑酷），good 里却没有「推进」：程序补一项（横版往右、竖版往上）。
    补错了也不怕：玩下来画面从来没滚过，review 会指出来再问。"""
    if any(g["kind"] == "advance" for g in spec):
        return spec
    kind = f"{info.get('type') or ''} {info.get('genre') or ''}"
    if not any(w in kind for w in ("横版", "竖版", "跑酷", "卷轴")):
        return spec
    way = "up" if "竖版" in kind else "right"
    return [{"kind": "advance", "what": "", "dir": way, "weight": 1.0}] + spec


def describe(spec):
    """给人看 / 写进日志的一句话。"""
    words = []
    for g in spec:
        k, w = g["kind"], g["what"]
        s = {"number": f"「{w}」{'涨' if g.get('dir') == 'up' else '降'}", "bar": f"「{w}」条{'变长' if g.get('dir') == 'up' else '变短'}",
             "count": f"{w}{'变多' if g.get('dir') == 'up' else '变少'}", "near": f"离{w}近", "on": f"{w}到位",
             "text": f"出现「{w}」是{'好事' if g.get('good') else '坏事'}", "alive": "活得久", "explore": "去新地方",
             "advance": f"往{ {'right': '右', 'left': '左', 'up': '上', 'down': '下'}.get(g.get('dir'), '右')}推进",
             "none": "没有目标"}[k]
        words.append(s + (f"×{g['weight']:g}" if g["weight"] != 1 else "") + ("（还不会量）" if k in NOT_MEASURED else ""))
    return "，".join(words)


@dataclass
class Observation:
    """这一帧程序量到的东西。"""
    numbers: dict = field(default_factory=dict)     # 名字 → 数（HUD 读的；名字和名目都放进来）
    texts: list = field(default_factory=list)        # 画面上的字（HUD 那几行）
    counts: dict = field(default_factory=dict)       # 东西的名字 / 外观 → 有几个
    dist: dict = field(default_factory=dict)         # 东西的名字 / 外观 → 我离它多远（格）；看不到就没有
    cell: tuple = None                               # 我在哪一格
    travel: tuple = None                             # 到现在一共推进了多少像素 (x, y)：镜头走的 + 我在屏幕上挪的（Odometer 算）
    width: int = 0                                   # 画面宽（像素）：推进的量按「几个画面宽」算
    t: float = 0.0                                   # 这一局开始到现在几秒


def _lookup(d, what):
    """按名字找：先完全一样，再互相包含（「金币」对「金币数」）。"""
    if not what:
        return None
    if what in d:
        return d[what]
    for k, v in d.items():
        if k and (what in str(k) or str(k) in what):
            return v
    return None


def _has(texts, words):
    low = " ".join(texts).lower()
    return any(w.lower() in low for w in words)


class RewardSpec:
    def __init__(self, spec=None):
        self.spec = parse(spec)
        self.rounds = []                             # 每局量到的情况，核对选择用
        self.new_round()

    # ---- 每局 ----
    def new_round(self):
        self.prev = None
        self.seen_cells = set()
        self.progress = 0.0                          # 这一局累计的事件奖励（代替原来的「得分」传给物体模型）
        self.shaping = 0.0
        self.won = self.lost = False
        self.moved = {}                              # 每个数这一局变过几次（核对用）
        self.saw_win = self.saw_lose = False

    def step(self, ob):
        """这一帧 → (事件奖励, 引导奖励, 结束: None / "win" / "lose")。"""
        p, ev, sh, end = self.prev, 0.0, 0.0, None
        for k, v in ob.numbers.items():              # 每个数变没变都记着：核对「选的数是不是真在动」
            if p is not None and k in p.numbers and p.numbers[k] != v:
                self.moved[k] = self.moved.get(k, 0) + 1
        win_now, lose_now = _has(ob.texts, WIN_WORDS), _has(ob.texts, LOSE_WORDS)
        self.saw_win |= win_now
        self.saw_lose |= lose_now
        for g in self.spec:
            k, w, what = g["kind"], g["weight"], g["what"]
            if k == "number" and p is not None:
                a, b = _lookup(p.numbers, what), _lookup(ob.numbers, what)
                if a is not None and b is not None and a != b:
                    ev += w * (b - a) * (1 if g["dir"] == "up" else -1)
            elif k == "count" and p is not None:
                a, b = _lookup(p.counts, what), _lookup(ob.counts, what)
                if a is not None and b is not None and a != b:
                    ev += w * (b - a) * (1 if g["dir"] == "up" else -1)
            elif k == "text":
                now = any(x in " ".join(ob.texts) for x in [what] if x) or (win_now if g["good"] else lose_now)
                before = p is not None and (any(x in " ".join(p.texts) for x in [what] if x)
                                            or (_has(p.texts, WIN_WORDS) if g["good"] else _has(p.texts, LOSE_WORDS)))
                if now and not before:               # 刚出现的那一下才算
                    ev += w if g["good"] else -w
                    end = "win" if g["good"] else "lose"
            elif k == "near" and p is not None:
                a, b = _lookup(p.dist, what), _lookup(ob.dist, what)
                if a is not None and b is not None:
                    sh += w * 0.1 * (a - b)          # 近了一格 +0.1×比重
            elif k == "alive" and p is not None:
                sh += w * 0.01 * max(0.0, ob.t - p.t)
            elif k == "advance" and p is not None and ob.travel is not None and p.travel is not None:
                dx, dy = ob.travel[0] - p.travel[0], ob.travel[1] - p.travel[1]
                d = {"right": dx, "left": -dx, "down": dy, "up": -dy}[g["dir"]]
                sh += w * d / max(1, ob.width or 600)    # 往前走一个画面宽 +1×比重，往回走扣
            elif k == "explore" and ob.cell is not None and ob.cell not in self.seen_cells:
                self.seen_cells.add(ob.cell)
                sh += w * 0.05
        if end is None and lose_now and not (p is not None and _has(p.texts, LOSE_WORDS)):
            end = "lose"                             # 没选「输了」也认得出输了：结束这局
        self.won |= end == "win"
        self.lost |= end == "lose"
        self.progress += ev
        self.shaping += sh
        self.prev = ob
        return ev, sh, end

    def end_round(self):
        tr = self.prev.travel if self.prev is not None and self.prev.travel is not None else (0.0, 0.0)
        width = (self.prev.width if self.prev is not None else 0) or 600
        self.rounds.append({"progress": self.progress, "won": self.won, "lost": self.lost, "moved": dict(self.moved),
                            "saw_win": self.saw_win, "travel": (tr[0] / width, tr[1] / width)})
        self.new_round()

    # ---- 核对选择 ----
    def review(self):
        """玩了几局以后，经历和选择对不上就说出哪里不对（拿去再问模型）；对得上返回 None。"""
        rs = self.rounds[-4:]
        if len(rs) < REVIEW_AFTER:
            return None
        why = []
        chosen = {g["what"] for g in self.spec if g["kind"] == "number"}
        for g in self.spec:
            if g["kind"] == "number" and g["weight"] >= 0.5 and not any(_lookup(r["moved"], g["what"]) for r in rs):
                others = sorted({k for r in rs for k in r["moved"] if k not in chosen})
                why.append(f"选了「{g['what']}」，可是玩了 {len(rs)} 局它一次都没变" +
                           (f"；变过的数有：{'、'.join(others)}" if others else ""))
        if any(r["saw_win"] for r in rs) and not any(g["kind"] == "text" and g.get("good") for g in self.spec):
            why.append("画面上出现过「过关 / 赢了」这类字，可是没把它算成好事")
        if all(r["progress"] == 0 for r in rs) and not any(g["kind"] in ("alive", "explore", "near", "none") for g in self.spec):
            why.append(f"玩了 {len(rs)} 局，选的那几样一次都没给过奖励")
        for g in self.spec:
            if g["kind"] == "advance":
                axis = 0 if g["dir"] in ("right", "left") else 1
                far = [r["travel"][axis] for r in rs if "travel" in r]
                if far and all(abs(x) < 0.3 for x in far):
                    why.append(f"选了「往前推进」，可是玩了 {len(rs)} 局画面几乎没滚过")
        if not any(g["kind"] == "advance" for g in self.spec):
            for axis, (pos, neg) in ((0, ("right", "左")), (1, ("down", "上"))):
                far = [r["travel"][axis] for r in rs if "travel" in r]
                if far and all(abs(x) >= 1 for x in far) and (all(x > 0 for x in far) or all(x < 0 for x in far)):
                    way = {0: "右" if far[0] > 0 else "左", 1: "下" if far[0] > 0 else "上"}[axis]
                    why.append(f"每一局画面都一直跟着我往{way}滚（平均走了 {sum(map(abs, far)) / len(far):.1f} 个画面宽），"
                               f"可是没把「往{way}推进」算成好事")
        return "；".join(why) or None


# ---- 推进了多远：相邻两帧背景整体挪了多少，累加 ----

class Odometer:
    """镜头里程表。画面跟着我走时，背景往反方向退：背景往左挪 = 往右推进。
    做法：在上一帧找特征点，用光流跟到这一帧，取所有点位移的中位数。背景上的点是大多数，
    「我」和敌人这些自己会动的只占少数，带不偏。再加上「我」在屏幕上的位置变化，就是这一局推进了多远。"""
    MIN_POINTS = 12              # 跟上的点少于这么多：两帧对不上（换场景、闪屏），这一下不算
    MAX_STEP = 0.25              # 一帧最多挪画面的这么多；再多多半是跟错了

    def __init__(self):
        self.reset()

    def reset(self):
        self.prev, self.cam, self.me0 = None, [0.0, 0.0], None

    def update(self, rgb, me_px=None):
        import cv2
        import numpy as np
        g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        if self.prev is not None and self.prev.shape == g.shape:
            pts = cv2.goodFeaturesToTrack(self.prev, maxCorners=200, qualityLevel=0.01, minDistance=7)
            if pts is not None and len(pts) >= self.MIN_POINTS:
                nxt, ok, _ = cv2.calcOpticalFlowPyrLK(self.prev, g, pts, None, winSize=(21, 21), maxLevel=4)
                ok = ok.ravel() == 1
                if ok.sum() >= self.MIN_POINTS:
                    d = (nxt[ok] - pts[ok]).reshape(-1, 2)
                    mv = np.hypot(d[:, 0], d[:, 1]) >= 0.4      # 不动的点是分数、远景：只看动的那些
                    d = d[mv] if mv.sum() >= max(4, 0.1 * len(d)) else np.zeros((1, 2), np.float32)
                    sx, sy = float(np.median(d[:, 0])), float(np.median(d[:, 1]))
                    if abs(sx) <= self.MAX_STEP * g.shape[1] and abs(sy) <= self.MAX_STEP * g.shape[0]:
                        self.cam[0] -= sx        # 背景往左挪了（sx<0）：镜头往右走了 -sx
                        self.cam[1] -= sy
        self.prev = g
        if me_px is not None and self.me0 is None:
            self.me0 = me_px
        mx = (me_px[0] - self.me0[0]) if me_px is not None else 0.0
        my = (me_px[1] - self.me0[1]) if me_px is not None else 0.0
        return self.cam[0] + mx, self.cam[1] + my
