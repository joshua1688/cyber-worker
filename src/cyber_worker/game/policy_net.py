"""Small policy network: one network scores every option from its consequences; softmax over options.
Same weights for every option and every game (4 or 8 directions, fire or not). Pure numpy, trains in minutes.
python policy_net.py data/rand.jsonl data/test.jsonl"""
import collections
import json
import sys
import time

import numpy as np

HID = 64
SHARP = 1.0   # 教师模型的概率锐化（1 = 不锐化）


def move_vec(f, opts):
    """一个走法的后果 -> 一串数。也放进「跟其他选项比」的相对值：离目标比最好的那个远几步、空间比最大的小多少。"""
    live = [o for o in opts.values() if o["allowed"] and not o["blocked"]]
    tmin = min([o["target"] for o in live if o["target"] is not None], default=None)
    rmax = max([o["room"] for o in live], default=0)
    dmax = max([o["danger"] for o in live if o["danger"] is not None], default=None)
    amax = max([o["area"] for o in live if o.get("area") is not None], default=None)
    t = f["target"]
    return [
        1.0,
        float(not f["allowed"]), float(f["stay"]), float(f["blocked"]), float(f["hit_next"]), float(f["hit_soon"]),
        f["open"] / 20.0,
        (t / 30.0) if t is not None else 0.0, float(t is None), float(not f["reach"]),
        ((t - tmin) / 5.0) if (t is not None and tmin is not None) else 0.0,
        f["room"] / 60.0, float(f["room"] < 10), (rmax - f["room"]) / 60.0,
        (f["danger"] / 10.0) if f["danger"] is not None else 1.0, float(f["danger"] is None),
        ((dmax - f["danger"]) / 5.0) if (f["danger"] is not None and dmax is not None) else 0.0,
        float(f["danger"] is not None and f["danger"] <= 1),
        (f.get("chaser") / 20.0) if f.get("chaser") is not None else 1.0,
        float(f.get("chaser") is not None and f["chaser"] <= 2),
        (f.get("area") / 60.0) if f.get("area") is not None else 1.0,
        ((amax - f["area"]) / 30.0) if (f.get("area") is not None and amax is not None) else 0.0,
        float(f.get("area") is not None and f["area"] < 6),
        float(f.get("in_time") is True), float(f.get("in_time") is False),
        float(f.get("pit", False)),
        float(f.get("tight", False)), float(f.get("tail") is False), float(f.get("tail") is True),
    ]


def fire_vec(f, opts):
    return [1.0, float(f["none"]), float(f["ready"]), float(bool(f["hit_in"])),
            (f["hit_in"] or 0) / 6.0, float(f["later"])]


def load(path):
    rows = [json.loads(l) for l in open(path)]
    data = {"move": [], "fire": []}
    for r in rows:
        for q, vec in (("move", move_vec), ("fire", fire_vec)):
            if q not in r["facts"]:
                continue
            opts = r["facts"][q]
            names = list(opts)
            X = np.array([vec(opts[a], opts) for a in names], np.float32)
            p = r["gold"][q]["probabilities"]
            Y = np.array([p.get(a, 0.0) for a in names], np.float64) ** SHARP
            Y = (Y / Y.sum()).astype(np.float32)
            data[q].append((X, Y, names, r["game"]))
    return data


class Net:
    def __init__(self, d, seed=0):
        g = np.random.default_rng(seed)
        self.W1 = g.normal(0, 0.3, (d, HID)).astype(np.float32)
        self.w2 = g.normal(0, 0.3, HID).astype(np.float32)
        self.m = [np.zeros_like(self.W1), np.zeros_like(self.w2)]
        self.v = [np.zeros_like(self.W1), np.zeros_like(self.w2)]
        self.t = 0

    def score(self, X):
        h = np.maximum(0, X @ self.W1)
        return h @ self.w2, h

    def step(self, batch, lr=3e-3):
        gW1, gw2, loss = np.zeros_like(self.W1), np.zeros_like(self.w2), 0.0
        for X, Y, _, _ in batch:
            s, h = self.score(X)
            s = s - s.max()
            p = np.exp(s) / np.exp(s).sum()
            loss -= float((Y * np.log(p + 1e-9)).sum())
            ds = p - Y                          # 交叉熵对分数的梯度：跟教师模型的概率比
            gw2 += h.T @ ds
            dh = np.outer(ds, self.w2) * (h > 0)
            gW1 += X.T @ dh
        self.t += 1
        for i, (param, grad) in enumerate(((self.W1, gW1 / len(batch)), (self.w2, gw2 / len(batch)))):
            self.m[i] = 0.9 * self.m[i] + 0.1 * grad
            self.v[i] = 0.999 * self.v[i] + 0.001 * grad ** 2
            mh = self.m[i] / (1 - 0.9 ** self.t)
            vh = self.v[i] / (1 - 0.999 ** self.t)
            param -= lr * mh / (np.sqrt(vh) + 1e-8)
        return loss / len(batch)

    def pick(self, X):
        return int(np.argmax(self.score(X)[0]))


def train(items, epochs=15, bs=64, seed=0):
    net = Net(items[0][0].shape[1], seed)
    rng = np.random.default_rng(seed)
    for ep in range(epochs):
        idx = rng.permutation(len(items))
        loss = np.mean([net.step([items[i] for i in idx[k:k + bs]]) for k in range(0, len(idx), bs)])
        if ep in (0, epochs - 1):
            print(f"  第 {ep + 1} 轮 loss {loss:.3f}")
    return net


BAD = 0.02


def evaluate(net, items, label):
    stat = collections.defaultdict(lambda: [0, 0, 0])
    t = time.perf_counter()
    for X, Y, names, game in items:
        k = net.pick(X)
        s = stat[game]
        s[0] += 1
        s[1] += Y[k] >= 0.8 * Y.max()          # 选的是数一数二好的（几个方向一样好时选哪个都对）
        s[2] += Y[k] < BAD
    us = 1e6 * (time.perf_counter() - t) / len(items)
    n = sum(v[0] for v in stat.values())
    for g, (c, same, bad) in sorted(stat.items()):
        print(f"  {label:5s} {g:12s} 选得够好 {same / c:5.0%}  选到要命的 {bad / c:5.0%}")
    print(f"  {label:5s} {'合计':12s} 选得够好 {sum(v[1] for v in stat.values()) / n:5.0%}  "
          f"选到要命的 {sum(v[2] for v in stat.values()) / n:5.0%}  每次 {us:.0f} 微秒")


if __name__ == "__main__":
    tr, te = load(sys.argv[1]), load(sys.argv[2])
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    for q in ("move", "fire"):
        if not tr[q]:
            continue
        print(f"== {q}：训练 {len(tr[q])} 题（随机世界），考试 {len(te[q])} 题（没见过的游戏）")
        t = time.time()
        net = train(tr[q], seed=seed)
        evaluate(net, tr[q][:3000], "训练集")
        print(f"  训练用时 {time.time() - t:.0f} 秒，参数 {net.W1.size + net.w2.size} 个")
        if te[q]:
            evaluate(net, te[q], q)
        np.savez(f"policy_net_{q}.npz", W1=net.W1, w2=net.w2)
