"""像人一样操作的节奏和落点（human-like input）：回放工作流和助手两条路共用这一份，只算数，不碰鼠标键盘。

- 落点：控件（按钮、输入框、选项、列表行……）的有效可点区域里按二维正态分布落，中心最多、越往边越少，
  只落在中间 INNER 那一块（不点到边上）；能做命中测试的，挑出的点还要确认点下去真是这个控件；
  散开多少按控件大小（瞄准误差和目标宽度成正比，Fitts 定律里的有效宽度），手稳不稳每个人不同。
- 时间都按对数正态分布（人的反应、按键时间就是这样：多数集中，偶尔拖得长），不用均匀随机、不用固定值：
  到了先停一下再按（settle）、按下到松开（press_dwell）、双击两下之间（double_gap）、
  按键按住多久（key_dwell）、键和键之间（key_flight，词和标点后面停得久，偶尔一小串打得快）。
- 中文按输入法上屏的样子出字：两三个字一组一起出来，组和组之间停一下（typing_plan）。
- 手指划（swipe_path，触屏上精确地挪、拖动用）：速度按 Sigma-Lognormal（先快后慢，手的运动就是这样），
  路线略带弧度（BOW，触屏上朝拇指那一侧弯）、一路带一点手抖（TREMOR），终点准确落在目标上；按下后、抬手前各停一小下
  （touch_hold），连着划几下之间也停（swipe_gap）。
- 快划（flick_path，刷下一条、翻页、普通往下看）：短（屏幕的 20–35%）、快（约 0.1–0.25 秒），抬手时手指还在动，
  剩下的路靠系统的惯性（fling）走：真人单手刷手机就是这样，不会慢慢拖过大半个屏。
- 每个人一套固定的手感（HandProfile）：打字快慢、手稳不稳从名字定下来，一直沿用；快慢再按个性的话量、活泼调一点。
  每次全随机反而不像人：真人有自己稳定的节奏，只在这个基础上浮动。
"""
from __future__ import annotations

import hashlib
import math
import random
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

INNER = 0.8          # 只落在控件中间这么大的一块里（宽高各占这么多）
SPREAD = 0.13        # 落点的标准差 = 控件宽 / 高 × 这么多 × 手稳程度（中间 80% 里约 2.5σ）
SMALL = 20.0         # 控件这一边比这还短（点）：这一边就点中间（小图标、小勾选框不用散开）
CJK_CHAR = 0.30      # 中文平均每个字要多久（拼音敲完、选字上屏；秒）
LATIN_FLIGHT = 0.14  # 英文、数字键和键之间的中位数（约每分钟 70 个词的熟手偏慢一点）
WORD_PAUSE = 1.9     # 空格、标点后面的下一个键慢这么多倍
BURST = 0.15         # 偶尔一小串打得快的机会
BURST_X = 0.6        # 打得快时的倍数
GROUP = (1, 2, 2, 3, 3, 4)
LEFT_HANDED = 0.1    # 左撇子的比例  # 中文一次上屏几个字（随机挑）


@dataclass(frozen=True)
class HandProfile:
    """一个人的手感：speed > 1 打得快（间隔短），steady < 1 手稳（落点集中）。"""
    speed: float = 1.0
    steady: float = 1.0
    thumb: float = 1.0  # 用哪只手的拇指：1 右手、-1 左手（划的弧线朝这一侧弯）

    @staticmethod
    def of(name: str, talk: int = 5, lively: int = 5) -> HandProfile:
        """按名字定一套固定的手感；话多、活泼的打得快一点，话少、高冷的慢一点（各档 1–10，5 是中间）。"""
        seed = int.from_bytes(hashlib.sha256((name or "助手").encode("utf-8")).digest()[:8], "big")
        rng = random.Random(seed)
        base, steady = rng.uniform(0.85, 1.15), rng.uniform(0.8, 1.2)
        lean = ((talk - 5) + (lively - 5)) / 10  # -0.8 … 1.0
        thumb = -1.0 if rng.random() < LEFT_HANDED else 1.0
        return HandProfile(speed=round(max(0.6, base * (1 + 0.25 * lean)), 3), steady=round(steady, 3), thumb=thumb)


DEFAULT = HandProfile()


def lognormal(rng: random.Random, median: float, sigma: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, rng.lognormvariate(math.log(median), sigma)))


TRIES = 8  # 挑的点不在有效区域里（被别的东西盖着、不是这个控件）：最多重挑几次，都不行就点中心


def aim(rect: tuple[float, float, float, float], rng: random.Random, hand: HandProfile = DEFAULT,
        hits: Callable[[float, float], bool] | None = None) -> tuple[float, float]:
    """在控件 (x, y, w, h) 里挑一个落点：中心附近最多，不出中间 INNER 那一块。
    hits：这一点点下去是不是真落在这个控件上（命中测试）；给了就只挑命中的点，挑不到就用中心。"""
    x, y, w, h = rect
    if hits is not None:
        for _ in range(TRIES):
            p = aim(rect, rng, hand)
            if hits(*p):
                return p
        return x + w / 2, y + h / 2

    def axis(start: float, size: float) -> float:
        mid = start + size / 2
        if size < SMALL:
            return mid
        half = size * INNER / 2
        off = rng.gauss(0.0, size * SPREAD * hand.steady)
        return mid + max(-half, min(half, off))

    return axis(x, w), axis(y, h)


def settle(rng: random.Random) -> float:
    """光标到了以后、按下之前停多久。"""
    return lognormal(rng, 0.11, 0.5, 0.04, 0.6)


def press_dwell(rng: random.Random) -> float:
    """鼠标按下到松开。"""
    return lognormal(rng, 0.095, 0.3, 0.05, 0.25)


def double_gap(rng: random.Random) -> float:
    """双击：第一下松开到第二下按下（远小于系统的双击时限）。"""
    return lognormal(rng, 0.12, 0.25, 0.07, 0.22)


def key_dwell(rng: random.Random) -> float:
    """一个键按住多久。"""
    return lognormal(rng, 0.09, 0.3, 0.04, 0.2)


def _cjk(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in ("W", "F") and not unicodedata.category(ch).startswith("P")


def _breaks(ch: str) -> bool:
    return ch.isspace() or unicodedata.category(ch).startswith("P")


def key_flight(rng: random.Random, prev: str, hand: HandProfile = DEFAULT) -> float:
    """上一个键是 prev，到下一个键要多久。"""
    median = LATIN_FLIGHT * (WORD_PAUSE if prev and _breaks(prev) else 1.0)
    if rng.random() < BURST:
        median *= BURST_X
    return lognormal(rng, median / hand.speed, 0.4, 0.03, 1.5)


def typing_plan(text: str, rng: random.Random, hand: HandProfile = DEFAULT) -> list[tuple[str, float]]:
    """一段字怎么出：[(这一下出的字, 出之前等多久)]。中文两三个字一组一起上屏（等的是敲拼音、选字的时间），
    其他的一个键一个键出。第一下之前不等。"""
    out: list[tuple[str, float]] = []
    i, prev = 0, ""
    while i < len(text):
        ch = text[i]
        if _cjk(ch):
            n = rng.choice(GROUP)
            j = i
            while j < len(text) and j - i < n and _cjk(text[j]):
                j += 1
            piece = text[i:j]
            wait = lognormal(rng, CJK_CHAR * len(piece) / hand.speed, 0.35, 0.12, 3.0)
        else:
            piece, j = ch, i + 1
            wait = key_flight(rng, prev, hand)
        out.append((piece, 0.0 if not out else wait))
        prev, i = piece[-1], j
    return out


# 触屏上的一划（swipe）：位置按 Sigma-Lognormal 模型走（手的速度曲线是对数正态：起步快、收尾拖得长），
# 不走直线，略带弧度和手指的细小抖动。按住先停一下再动，划到了停一下再抬手（不甩出惯性，滚多远就是多远）。
SWIPE_SECONDS = 0.28   # 划 SWIPE_REF 点那么远的中位用时
SWIPE_REF = 400.0
SWIPE_STEP = 0.008     # 每隔多久报一次手指位置（触屏约 120 Hz）
BOW = 0.04             # 弧度：偏离直线的最大距离 ≈ 距离 × 这么多（标准差）
TREMOR = 0.35          # 手指抖动（点，标准差，乘手稳程度）


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def swipe_path(start: tuple[float, float], end: tuple[float, float], rng: random.Random,
               hand: HandProfile = DEFAULT, bend: float | None = None,
               seconds: float | None = None) -> list[tuple[float, float, float]]:
    """从 start 划到 end：[(x, y, 距上一点的秒数)]，最后一点就是 end。
    bend：弧线朝哪边弯（1 / -1，拇指那一侧）；不给就随机。seconds：一共用多久；不给按距离和手的快慢。"""
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    if dist < 1:
        return [(end[0], end[1], SWIPE_STEP)]
    if seconds is None:
        seconds = lognormal(rng, SWIPE_SECONDS * (dist / SWIPE_REF) ** 0.4 / hand.speed, 0.2, 0.12, 1.2)
    sigma = rng.uniform(0.25, 0.4)
    mu = math.log(seconds) - 2.576 * sigma  # 到 seconds 时走完 99.5%
    bow = max(-2.5 * BOW, min(2.5 * BOW, rng.gauss(0.0, BOW))) * dist
    if bend is not None:
        bow = math.copysign(abs(bow), bend)
    nx, ny = -dy / dist, dx / dist  # 垂直于划的方向
    n = max(8, round(seconds / SWIPE_STEP))
    out = []
    for i in range(1, n + 1):
        t = seconds * i / n
        p = 1.0 if i == n else _phi((math.log(t) - mu) / sigma)
        side = bow * math.sin(math.pi * p)
        shake = 0.0 if i == n else TREMOR * hand.steady
        out.append((start[0] + dx * p + nx * side + rng.gauss(0.0, shake),
                    start[1] + dy * p + ny * side + rng.gauss(0.0, shake), seconds / n))
    out[-1] = (end[0], end[1], seconds / n)
    return out


FLICK_SECONDS = 0.16   # 快划的中位用时（抬手前那一段）
RUSH_SECONDS = 0.07   # 急着划到头时一下的中位用时
FLICK_LAND = 0.02      # 快划起步时走不到全程这么多的那几个点去掉
FLICK_RUN = 1.6        # 快划按「本来要划到 FLICK_RUN 倍远」出轨迹，走到要的距离就抬手：抬手时手指还在动


def flick_path(start: tuple[float, float], end: tuple[float, float], rng: random.Random,
               hand: HandProfile = DEFAULT, bend: float | None = None,
               seconds: float = FLICK_SECONDS) -> list[tuple[float, float, float]]:
    """快划：从 start 往 end 方向甩一下，到 end 就抬手（这时还在动，后面的路交给系统的惯性）。
    [(x, y, 距上一点的秒数)]，最后一点就是 end。"""
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    if dist < 1:
        return [(end[0], end[1], SWIPE_STEP)]
    took = lognormal(rng, seconds / hand.speed, 0.25, seconds / 2, 0.3)
    far = (start[0] + dx * FLICK_RUN, start[1] + dy * FLICK_RUN)
    out = []
    for x, y, dt in swipe_path(start, far, rng, hand, bend, seconds=took * FLICK_RUN):
        out.append((x, y, dt))
        if ((x - start[0]) * dx + (y - start[1]) * dy) / dist >= dist:  # 沿划的方向走够了
            break
    whole = sum(dt for _, _, dt in out)
    while len(out) > 4 and math.dist(out[0][:2], start) < FLICK_LAND * dist:
        out.pop(0)  # 快划时手指带着速度落下去：原地起步那一小段不要
    slower = whole / sum(dt for _, _, dt in out)  # 整下用时不变
    off_x, off_y = end[0] - out[-1][0], end[1] - out[-1][1]
    last = math.dist(out[-1][:2], start) or 1
    path = []
    for x, y, dt in out:  # 弧线没正好落在 end：偏的这点按走了多远匀到整段路上，抬手前不横着拐一下
        p = math.dist((x, y), start) / last
        path.append((x + off_x * p, y + off_y * p, dt * slower))
    return path


def touch_hold(rng: random.Random) -> float:
    """手指按下以后、开始划之前停多久（也用在划到以后、抬手之前）。"""
    return lognormal(rng, 0.05, 0.4, 0.02, 0.15)


def settle_hold(rng: random.Random) -> float:
    """慢慢拖到位以后、抬手之前停多久。停得比约 0.04 秒短，系统会当成甩、接着靠惯性滑出去，走多远就没准了。"""
    return lognormal(rng, 0.13, 0.15, 0.1, 0.2)


def flick_hold(rng: random.Random) -> float:
    """快划时手指放上去到开始动之间停多久：几乎不停。放上去约 0.1 秒还没动，系统会先把手指下的那一项显示成按下。"""
    return lognormal(rng, 0.008, 0.3, 0.004, 0.015)


def swipe_gap(rng: random.Random) -> float:
    """连着划几下时，两下之间停多久。"""
    return lognormal(rng, 0.45, 0.35, 0.2, 1.2)


WHOLE_FROM = 40  # 这么多个字以上、或者带换行的，人也是写好了整段贴，不当场一个个打


def is_long(text: str) -> bool:
    return "\n" in text or len(text) >= WHOLE_FROM
