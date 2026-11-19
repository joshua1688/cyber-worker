"""下落摆放类的控制器（falling-block controller）：给 agent.py 的外层循环用。

  编码器：游戏区 → 格子（每格的颜色号）；正在落的那一块 = 和底下的堆不连着的那一组；预览里的下一块。
  世界模型：模型写的代码世界模型（code_world_model.py，拿经历核对过的）优先；没有就用规则说法拟合（falling.fit）。
  规划：在世界模型里推演每种「转几下 × 放哪一列」，共用价值函数打分；权重来自在想象里训练（imagination.py）。
  经验回放：每放一块记一条（状态、动作、下一状态、得分变化、输没输）。
"""
import json
import os
import time

import cv2
import numpy as np

from . import code_world_model as cwm
from . import env
from .genre.search import best
from .genre.templates.falling import DEFAULT_RULES, Falling, State, fit, place, turns
from .genre.value import DEFAULT as DEFAULT_W
from .genre.value import Weights
from .paths import KNOW
from .replay_buffer import ReplayBuffer

LOOK_AHEAD = os.environ.get("PA_AHEAD", "1") == "1"
HIER = os.environ.get("RP_HIER", "1") == "1"   # 摆放由通用分层智能体（behavior.ModelAgent）决定；0 = 回退旧规划
TRUST_CODE = 0.95
FIT_TRUST = 0.8
OVER_AFTER = 1.5      # 没有正在落的块、盘面又这么久不变：这局结束了       # 拟合出的规则至少推对这么多，才换上     # 代码世界模型一步预测准确率到这么高，才用它推演
log = print


# ---------- 下落摆放：认画面 ----------

def pitch_of(mask, width, height):
    """格子边长：先量一个格子画出来有多大（方的、圆的都行），再找最小的、能把游戏区宽高都整除的间距。只看形状。"""
    k, _, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=4)
    sizes = [min(w, h) for x, y, w, h, a in st[1:] if min(w, h) >= 6 and a >= 0.6 * w * h and max(w, h) <= 1.3 * min(w, h)]
    if not sizes:
        return None
    side = int(np.bincount(sizes).argmax())
    for p in range(side, int(side * 1.5) + 1):
        if abs(width / p - round(width / p)) * p <= 2 and abs(height / p - round(height / p)) * p <= 2:
            return p
    return side


class Palette:
    """见过的颜色：同一种颜色给同一个号。不预设有几种、是什么色。"""

    def __init__(self):
        self.cols = []

    def id(self, rgb):
        for i, c in enumerate(self.cols):
            if np.abs(c - rgb).sum() <= 60:
                return i + 1
        self.cols.append(rgb.astype(int))
        return len(self.cols)


class Board:
    """把游戏区读成格子：0 = 空，别的数 = 第几种颜色。"""

    def __init__(self, rgb):
        (self.x0, self.y0, self.x1, self.y1), self.bg = env.play_area(rgb)
        self.pitch, self.pal = None, Palette()

    def mask(self, rgb):
        area = rgb[self.y0:self.y1, self.x0:self.x1].astype(int)
        return np.abs(area - np.array(self.bg)).sum(2) > 60

    def calibrate(self, rgb):
        p = pitch_of(self.mask(rgb), self.x1 - self.x0, self.y1 - self.y0)
        if p:
            self.pitch = p
            self.W = round((self.x1 - self.x0) / p)
            self.H = round((self.y1 - self.y0) / p)
        return self.pitch

    def cells(self, rgb):
        area = rgb[self.y0:self.y1, self.x0:self.x1].astype(int)
        m = np.abs(area - np.array(self.bg)).sum(2) > 60
        p = self.pitch
        g = np.zeros((self.H, self.W), np.int16)
        for r in range(self.H):
            for c in range(self.W):
                y, x = int((r + 0.5) * p), int((c + 0.5) * p)
                patch = m[max(0, y - 2):y + 3, max(0, x - 2):x + 3]
                if y < m.shape[0] and x < m.shape[1] and patch.mean() > 0.5:
                    g[r, c] = self.pal.id(np.median(area[max(0, y - 2):y + 3, max(0, x - 2):x + 3].reshape(-1, 3), 0))
        return g


def next_piece(board, rgb):
    """预览里的下一块：游戏区外面、和格子一样大的方块 / 圆凑成的那一组（带颜色）。找不到就是 None。"""
    m = (np.abs(rgb.astype(int) - np.array(board.bg)).sum(2) > 60).astype(np.uint8)
    m[board.y0:board.y1, board.x0:board.x1] = 0
    k, _, st, cen = cv2.connectedComponentsWithStats(m, connectivity=4)
    side = board.pitch
    sq = [(cx, cy) for (x, y, w, h, a), (cx, cy) in zip(st[1:], cen[1:])
          if abs(w - h) <= 2 and side * 0.6 <= w <= side * 1.1 and a >= 0.6 * w * h]
    if not 2 <= len(sq) <= 6:
        return None
    x0, y0 = min(x for x, _ in sq), min(y for _, y in sq)
    cells = {(round((x - x0) / side), round((y - y0) / side), board.pal.id(rgb[int(y), int(x)].astype(int))) for x, y in sq}
    return turns(cells) if len(cells) == len(sq) else None


def split_piece(g):
    """正在落的那一块 = 和底下的堆不连着、离顶最近的一组格子（4 连通，不看颜色）。返回（块的格子 (x,y,色)，去掉它的盘面）。"""
    k, lab = cv2.connectedComponents((g > 0).astype(np.uint8), connectivity=4)
    groups = []
    for i in range(1, k):
        ys, xs = np.nonzero(lab == i)
        if ys.max() == g.shape[0] - 1:
            continue                          # 碰到底：是堆
        groups.append((ys.min(), [(int(x), int(y), int(g[y, x])) for x, y in zip(xs, ys)]))
    groups = [x for x in groups if 1 <= len(x[1]) <= 6]
    if not groups:
        return None, g
    top = min(groups, key=lambda t: t[0])[1]
    rest = g.copy()
    for x, y, _ in top:
        rest[y, x] = 0
    return top, rest


def fall_left(rest, piece):
    """这一块还能往下落几格。"""
    H = rest.shape[0]
    k = 0
    while all(y + k + 1 < H and not rest[y + k + 1, x] for x, y, _ in piece):
        k += 1
    return k


def norm(cells):
    mx, my = min(x for x, _, _ in cells), min(y for _, y, _ in cells)
    return tuple(sorted((x - mx, y - my, c) for x, y, c in cells))


def left_of(cells):
    return min(x for x, _, _ in cells)


def occupied(b):
    return (b > 0).astype(np.uint8)


# ---------- 规则：模型给，经历核对，确认过的存下来 ----------

CHECK_AFTER = 2       # 连着几块对不上预测，就把前后盘面交给模型改规则
REVISE_MAX = 3        # 一局最多请它改几次：改不对就照实说，不一直问
REVISE_PROMPT = """一个下落摆放类游戏。我照下面的规则推演，结果和画面对不上。
现在的规则：{rules}
放这一块之前的盘面（. 是空，数字是颜色号）：
{before}
这一块（颜色号）放在第 {x} 列（从 0 数）：{piece}
照规则推演，放完应该是：
{expect}
画面上实际是：
{actual}
画面上的说明文字：{words}
看哪条规则错了，只回改好的整套规则 JSON（同样的四项 clear / n / after / land，取值同上），不要解释："""


def score_of(words, label):
    """得分 = 模型说的那几个字后面紧跟的数。"""
    import re
    if not label:
        return None
    m = re.search(re.escape(re.sub(r"\s", "", label)) + r"\D{0,3}?(\d+)", re.sub(r"\s", "", words))
    return int(m.group(1)) if m else None


def grid_text(b):
    return "\n".join("".join("." if v == 0 else str(int(v) % 10) for v in row) for row in b[-10:])


REFIT_EVERY = 8       # 每多记这么多块经历，世界模型重新拟合一次规则


def load_replay(app):
    """经验回放：（放之前的盘面, 这一块, 放在第几列, 放之后实际的盘面）。"""
    return [(np.array(t["s"]["grid"], np.int16), tuple(map(tuple, t["a"]["shape"])), int(t["a"]["x"]),
             np.array(t["s2"]["grid"], np.int16)) for t in cwm.load_transitions(app)]


def remember(app, before, shape, x, after, reward=None, done=False):
    """记一条经历（统一格式：状态、动作、下一状态、得分变化、输没输）。"""
    ReplayBuffer(app, "falling").add({"grid": before.tolist()}, {"shape": [list(c) for c in shape], "x": int(x)},
                                     {"grid": after.tolist()}, reward, done)


def load_know(app):
    f = KNOW / f"{app}.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}


def save_know(app, know):
    KNOW.mkdir(exist_ok=True)
    (KNOW / f"{app}.json").write_text(json.dumps(know, ensure_ascii=False, indent=1))


def ask_text(prompt):
    import re
    body = {"model": env.MODEL, "temperature": 0.1, "max_tokens": 400, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": prompt}]}
    out = env.post(env.URL, body)["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", out, flags=re.S), re.S)
    return json.loads(m.group(0)) if m else {}


def clean_rules(r):
    r = {k: v for k, v in (r or {}).items() if k in DEFAULT_RULES and v not in (None, "", "null")}
    out = {**DEFAULT_RULES, **r}
    for k, ok in (("clear", ("row", "group")), ("after", ("shift", "each")), ("land", ("rigid", "each"))):
        if out[k] not in ok:                   # 不在约定的说法里：当没说，用默认
            out[k] = DEFAULT_RULES[k]
    if out["clear"] == "group":
        try:
            out["n"] = int(out.get("n") or 4)
        except (TypeError, ValueError):
            out["n"] = 4
    return out


def same_board(a, b):
    """比形状和颜色是不是一样的分法（颜色号可能对不上，只看哪些格同色）。"""
    if (a > 0).tolist() != (b > 0).tolist():
        return False
    pairs = {}
    for x, y in zip(a[a > 0].tolist(), b[b > 0].tolist()):
        if pairs.setdefault(x, y) != y:
            return False
    return True


TRIAL = 4             # 开局试放几块，再把结果交给模型确认
CONFIRM_PROMPT = """你开局时说这个游戏是「{genre}」，规则是 {rules}。我先照着试了一下：
{report}
这是不是你说的玩法？只回 JSON：{{"same": true或false, "why": "一句话", "rules": 确认或改好的整套规则（同样的四项 clear / n / after / land）}}"""


def fall_tick(look, wait=2.5):
    """不按键，看它自己多久往下掉一格（秒）。看不出来返回 None。"""
    first, _ = look()
    if not first:
        return None
    y0, t0 = max(y for _, y, _ in first), time.monotonic()
    while time.monotonic() - t0 < wait:
        p, _ = look()
        if p and max(y for _, y, _ in p) > y0:
            return (time.monotonic() - t0) / (max(y for _, y, _ in p) - y0)
    return None


def probe_keys(win, look, keys):
    """开局试键：每个键按一下，看正在落的那一块怎么变。返回一句句「按了什么 → 看到什么」。"""
    out = []
    tick = fall_tick(look)
    if tick:
        out.append(f"不按键时它自己往下掉，大约 {tick:.1f} 秒一格")
        log("  试键 " + out[-1])
    for name, k in keys.items():
        if not k or name == "下":
            continue
        before, _ = look()
        if not before:
            time.sleep(0.3)
            before, _ = look()
        if not before:
            break
        t0 = time.monotonic()
        win.key(k); time.sleep(0.1)
        after, _ = look()
        fell = int((time.monotonic() - t0) / tick) if tick else 0    # 等画面这段时间它自己会往下掉几格：不算按键的效果
        top_before = min(y for _, y, _ in before)
        if after and min(y for _, y, _ in after) < top_before and norm(after) != norm(before):
            seen = "那一块一下落到底锁住了，顶上冒出了新的一块"   # 换了一块：不能拿它和原来那块比
        elif not after:
            seen = "那一块落到底锁住了"
        elif after == before:
            seen = "什么也没变"
        else:
            dx = left_of(after) - left_of(before)
            dy = max(y for _, y, _ in after) - max(y for _, y, _ in before) - fell
            turned = norm(after) != norm(before)
            seen = "；".join(x for x in (f"横着挪了 {dx:+d} 格" if dx else "", f"往下 {dy} 格" if dy >= 1 else "",
                                         "形状 / 朝向变了" if turned else "") if x) or "只是自己往下掉了一格"
        out.append(f"按「{name}」（{k}）：{seen}")
        log("  试键 " + out[-1])
        if name == "左" and "-1" in seen:
            win.key(keys["右"]); time.sleep(0.05)
    return out


class CodeFalling(Falling):
    """推演用模型写、经历核对过的代码世界模型；「离消掉多近」还按规则说法算。"""

    def __init__(self, rules, step):
        super().__init__(rules)
        self._step = step

    def step(self, s, a):
        try:
            g, r, done = self._step(s.board.copy(), [list(c) for c in s.piece[a[0]]], int(a[1]))
            return State(np.asarray(g, np.int16), s.nxt, None), float(r or 0), bool(done)
        except Exception:
            return super().step(s, a)


def world_model(app, rules, say):
    """这个游戏的世界模型：核对过的代码优先，不然用规则说法。"""
    f = cwm.spec_of("falling").code_path(app)
    if f.exists():
        code = f.read_text()
        trans = cwm.load_transitions(app)
        acc, _ = cwm.check(code, trans) if trans else (0.0, [])
        if acc >= TRUST_CODE:
            say(f"世界模型：模型写的代码，{len(trans)} 条经历里一步预测准确率 {acc:.0%}")
            return CodeFalling(rules, cwm.compile_step(code))
        say(f"世界模型：代码只推对 {acc:.0%}，先用规则说法")
    return Falling(rules)


# ---------- 下落摆放：玩一局 ----------

def play_round(app, win, grab, keys, rules, know, seconds, score_now=lambda: None, say=print):
    global log
    log = say
    replay = load_replay(app)
    if replay:
        fitted, score = fit(replay, same_board, rules)
        log(f"以前记下 {len(replay)} 块经历：规则说法里最能解释它们的是 {fitted}（推对 {score:.0%}）")
        if score >= FIT_TRUST:
            rules = fitted
    t = world_model(app, rules, log)
    w = Weights(**know["weights"]) if know.get("weights") else DEFAULT_W
    planner = None                                 # 通用分层智能体（和贪吃蛇、跑酷同一个类），RP_HIER=0 回退旧规划
    if know.get("weights"):
        log(f"打分权重：以前在脑子里练出来的 {know['weights']}")
    rgb = grab()
    board = Board(rgb)
    if not board.calibrate(rgb):
        log("认不出格子"); return
    log(f"游戏区 {board.x1 - board.x0}×{board.y1 - board.y0}，格子 {board.pitch}px → {board.W} 列 × {board.H} 行")
    log(f"规则：{rules}" + ("（以前玩出来、确认过的）" if know.get("confirmed") else "（模型看画面说的，还没核对）"))
    left, right, turn = keys.get("左") or "left", keys.get("右") or "right", keys.get("转") or "up"
    drop_key, down = keys.get("直接落下"), keys.get("下") or "down"

    def look():
        return split_piece(board.cells(grab()))

    tried = [] if know.get("confirmed") else probe_keys(win, look, {"左": left, "右": right, "转": turn,
                                                                     "直接落下": drop_key, "下": down})
    placed, end, last_spawn, expect, last, last_sc = 0, time.time() + seconds, time.time(), None, None, score_now()
    still = None
    wrong, right_n, revised, reported, mism = 0, 0, 0, bool(know.get("confirmed")), 0
    while time.time() < end:
        piece, rest = look()
        if not piece:                          # 没有正在落的块：盘面也一直不变，就是这局结束了（不看是哪个游戏的结束字样）
            if still is None or (rest != still[0]).any():
                still = (rest.copy(), time.time())
            elif time.time() - still[1] > OVER_AFTER:
                log(f"{OVER_AFTER:.1f} 秒没有新块、盘面也没变：这一局结束了"); break
            time.sleep(0.03); continue
        still = None
        last_spawn = time.time()
        if last is not None:                   # 记经历；攒够了就让世界模型重新拟合规则
            sc = score_now()
            remember(app, last[0], last[1], last[2], rest, None if sc is None or last_sc is None else sc - last_sc)
            last_sc = sc
            replay.append((last[0], last[1], last[2], rest.copy()))
            if len(replay) % REFIT_EVERY == 0:
                fitted, score = fit(replay, same_board, t.rules)
                if fitted != t.rules and score >= FIT_TRUST:   # 推对得不够多：多半是经历读错了，不换
                    log(f"  世界模型：{len(replay)} 块经历里 {fitted} 推对 {score:.0%}，比现在的规则好，换上")
                    t.rules = fitted
                    if know.get("confirmed"):
                        know["rules"] = fitted
                        save_know(app, know)
        if expect is not None:                 # 核对上一块的推演
            if same_board(rest, expect):
                right_n += 1
                wrong = 0
            else:
                wrong += 1
                mism += 1
                log(f"  盘面和推演对不上（连着第 {wrong} 次）")
                if wrong >= CHECK_AFTER and revised < REVISE_MAX:
                    revised += 1
                    words = know.get("words") or ""
                    b0, sh, gx = last
                    got = clean_rules(ask_text(REVISE_PROMPT.format(
                        rules=json.dumps(t.rules, ensure_ascii=False), before=grid_text(b0),
                        x=gx, piece=sh, expect=grid_text(expect), actual=grid_text(rest), words=words)))
                    log(f"  请模型改规则：{t.rules} → {got}")
                    t.rules, wrong, right_n = got, 0, 0
        if not reported and placed >= TRIAL:   # 试完了：键和头几块的结果交给模型，等它确认是不是这个玩法
            reported = True
            report = tried + [f"按你的规则放了 {placed} 块：{placed - mism} 块和推演一样，{mism} 块对不上"]
            got = ask_text(CONFIRM_PROMPT.format(genre=know.get("genre"), rules=json.dumps(t.rules, ensure_ascii=False),
                                                 report="\n".join("- " + x for x in report)))
            log("  试玩结果交给模型：\n    " + "\n    ".join(report))
            log(f"  模型：{'就是这个玩法' if got.get('same') else '玩法要改'}（{got.get('why')}）规则 {got.get('rules')}")
            if got.get("rules"):
                t.rules = clean_rules(got["rules"])
            if got.get("same") and mism == 0:
                know.update(rules=t.rules, confirmed=True)
                save_know(app, know)
                log(f"  确认了，存下来：{t.rules}")
        shapes = turns(piece)
        nxt = next_piece(board, grab()) if LOOK_AHEAD else None
        if HIER:
            from .behavior import ModelAgent
            from .state import from_falling
            depth = 2 if nxt else 1
            if planner is None or planner.options["advance"].depth != depth or planner.weights is not w:
                planner = ModelAgent(t, depth=depth, collect_depth=1, horizon=depth, weights=w)
            now = score_now()
            r, x = planner.act(from_falling(State(rest, shapes, nxt), now if isinstance(now, int | float) else 0))
        else:
            (r, x), _ = best(t, State(rest, shapes, nxt), depth=2 if nxt else 1, w=w)
        want = shapes[r]
        for _ in range(4):                     # 转到形状（连颜色）对上为止：每个游戏转法不一样，不假设
            if norm(piece) == want:
                break
            win.key(turn); time.sleep(0.06)
            p, _ = look()
            piece = p or piece
        for _ in range(3):                     # 横着挪：一口气按到位，按完看一眼，不对再补
            cx = left_of(piece)
            if cx == x:
                break
            for _ in range(abs(cx - x)):
                win.key(left if cx > x else right); time.sleep(0.015)
            time.sleep(0.03)
            p, _ = look()
            piece = p or piece
        got_x, got = left_of(piece), norm(piece)
        if got != want or got_x != x:
            log(f"第{placed + 1}块 想放 转{r} x={x}  ✕ 实际 x={got_x} 形状{'对' if got == want else '不对'}")
        if drop_key:
            win.key(drop_key)
        else:
            p, now_rest = look()
            piece = p or piece
            for _ in range(fall_left(now_rest if p else rest, piece)):
                win.key(down); time.sleep(0.03)
        res = place(rest, got, got_x, t.rules)
        expect = res[0] if res else None
        last = (rest, got, got_x)
        placed += 1
        time.sleep(0.15)
    if last is not None:                       # 最后一块：放下去以后输了
        g = Board.cells(board, grab()) if board.pitch else last[0]
        remember(app, last[0], last[1], last[2], split_piece(g)[1], None, True)
    log(f"放了 {placed} 块；规则最后是 {t.rules}")
    return placed


