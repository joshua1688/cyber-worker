"""从轨迹认运动规律：几种常见方式都去套，看哪种最能预测它刚才的下一步。

  曲线：按最近几帧拟合（一次 = 直线匀速，二次 = 抛物线 / 受重力）
  周期：照着 T 帧前的那一步走（来回、波浪）
  追踪：每步朝我拐一下
  不动
套不准的当乱走，交给「多留余地」。
"""
import numpy as np

MODELS = ["curve", "periodic", "homing", "habit", "still"]


class Habits:
    """同一种东西一起学：「上两步这么走，下一步通常怎么走」。来回、波浪、反弹、重力都能套。"""

    def __init__(self):
        self.table = {}

    def learn(self, cls, hist):
        d = [(hist[i][0] - hist[i - 1][0], hist[i][1] - hist[i - 1][1]) for i in range(1, len(hist))]
        if len(d) >= 3:
            key = (cls, d[-3], d[-2])
            self.table.setdefault(key, {})
            self.table[key][d[-1]] = self.table[key].get(d[-1], 0) + 1

    def next(self, cls, d1, d2):
        t = self.table.get((cls, d1, d2))
        if not t:
            return None
        return max(t, key=t.get)


HABITS = Habits()


def _habit(cls, hist, steps):
    d = [(hist[i][0] - hist[i - 1][0], hist[i][1] - hist[i - 1][1]) for i in range(1, len(hist))]
    if len(d) < 2:
        return None
    d1, d2 = d[-2], d[-1]
    x, y = hist[-1]
    out = []
    for _ in range(steps):
        nd = HABITS.next(cls, d1, d2)
        if nd is None:
            return out or None
        x, y = x + nd[0], y + nd[1]
        out.append((x, y))
        d1, d2 = d2, nd
    return out


def _curve(hist, steps):
    h = np.array(hist[-6:], float)
    n = len(h)
    if n < 2:
        return None
    t = np.arange(n)
    deg = 2 if n >= 4 else 1
    out = []
    cx, cy = np.polyfit(t, h[:, 0], deg), np.polyfit(t, h[:, 1], deg)
    for k in range(1, steps + 1):
        out.append((int(round(np.polyval(cx, n - 1 + k))), int(round(np.polyval(cy, n - 1 + k)))))
    return out


def _periodic(hist, steps):
    if len(hist) < 4:
        return None
    best = None
    d = [(hist[i][0] - hist[i - 1][0], hist[i][1] - hist[i - 1][1]) for i in range(1, len(hist))]
    for T in range(2, 9):
        if len(d) >= T + 2 and all(d[i] == d[i - T] for i in range(T, len(d))):
            best = T
            break
    if best is None:
        return None
    x, y = hist[-1]
    out = []
    for k in range(steps):
        dx, dy = d[len(d) - best + (k % best)]
        x, y = x + dx, y + dy
        out.append((x, y))
    return out


def _homing(hist, me, steps):
    x, y = hist[-1]
    out = []
    for _ in range(steps):
        dx, dy = me[0] - x, me[1] - y
        if abs(dx) > abs(dy):
            x += (dx > 0) - (dx < 0)
        else:
            y += (dy > 0) - (dy < 0)
        out.append((x, y))
    return out


def predict(model, hist, me, steps=1, cls=None):
    if model == "habit":
        return _habit(cls, hist, steps)
    if model == "curve":
        return _curve(hist, steps)
    if model == "periodic":
        return _periodic(hist, steps)
    if model == "homing":
        return _homing(hist, me, steps)
    return [hist[-1]] * steps


class Scorer:
    """每种外观的东西：每个运动方式「上一帧预测这一帧」猜中了几次。"""

    def __init__(self):
        self.hit, self.tried = {}, {}

    def record(self, cls, model, ok):
        k = (cls, model)
        self.tried[k] = self.tried.get(k, 0) + 1
        self.hit[k] = self.hit.get(k, 0) + ok

    def best(self, cls):
        """最准的运动方式和它的准确率（至少试过 3 次）。"""
        rates = {m: self.hit.get((cls, m), 0) / self.tried[(cls, m)] for m in MODELS if self.tried.get((cls, m), 0) >= 3}
        if not rates:
            return None, 0.0
        m = max(rates, key=lambda m: (rates[m], -MODELS.index(m)))
        return m, rates[m]
