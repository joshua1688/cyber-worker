"""自己摸键（action / affordance discovery）：每个候选键按一下、按住，量出「我」怎么变。所有游戏共用。

工作流是「假设 → 验证 → 修正」：模型先看画面说哪个键干什么（Claim），这里先只量说到的键；
说错的再在别的键里找真有这个效果的，改用它（Verdict）。

记的是量出来的效果，不是「跳」「蹲」这种名字：
- impulse  往上弹又落回原处（多高、在空中多久）
- shrink   按住时变矮（高度是原来的几倍）；grow 变高
- move     按住时一直往一个方向走（每秒多少像素）
- none     没反应
- unknown  按键前画面不动（停在结束画面、暂停），这次不算数，下次再试

认「我」用对照实验（controllability test）：按住一个键一小会儿，用多目标跟踪（tracking.py，卡尔曼 + 匈牙利配对）
看每样东西从按键那一刻照原来动法推下去偏了多远（多步预测残差）。按键后偏得远、按键前同样长的一段（对照）
偏得近的，才是按键引起的；同一个键按几次，都是同一样东西（前一次结束的地方接着下一次开始的地方），它就是我。
画面停住（帧之间没有变化）不算数；按键后整片画面都换了（背景建模 MOG2 看前景占比）是换场景，不算。
候选键只用不会打断游戏的：模型猜的那些 + 方向键 / WASD / 空格，从不按 Esc、回车、带 Cmd 的。
"""

from __future__ import annotations

import json
import math
import statistics
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from cyber_worker.automation.vision.change import foreground_share, frame_energy

from . import tracking as tk

Box = tk.Box
MIN_PX = 3.0  # 动了不到这么多像素不算动
MIN_SHARE = 0.15  # 或者不到自己大小的这么多

COMMON = ("space", "up", "down", "left", "right", "w", "a", "s", "d")  # 不认得的游戏也先试这些
NEVER = {"esc", "escape", "return", "enter", "tab", "delete", "backspace"}  # 会打断、退出、清空的，从不试
RETURN_NEAR = 0.25  # 落回到离原位不超过自己高度的这么多，算回来了
SHRINK = 0.8  # 按住时高度不到原来的这么多倍：变矮
GROW = 1.25
SCENE = 0.5  # 按键后画面这么大比例是前景（和按键前学到的背景不一样）：整个画面换了（重开、切场景）
BEFORE = 0.9  # 按键前看多久（秒）：学背景、给跟踪攒速度、当对照
WINDOW = 0.5  # 按键后这么久里看偏离；按键前同样长的一段当对照
RATIO = 2.5  # 按键后的偏离至少是按键前（对照）的这么多倍（再靠 AGREE 次都一样挡掉碰巧的）
HOLD_FIND = 0.3  # 认我时按住多久：按一下才有反应的（跳）和要按住的（走）都能看出来
REPEATS = 3  # 认我时同一个键最多按几次
AGREE = 2  # 几次都指向同一样东西才认
LIVE = 0.0005  # 相邻两帧变了的像素超过这么大比例，画面在动
AFTER = 1.0  # 按键后看多久（秒）
TRIES = 3  # 画面停住时最多重来几次
FROZEN = 0.6  # 按键后最后这么久（秒）画面一点都没变：中途停住了（游戏结束），这一下不算；短一点的静止很常见（方块两次下落之间）
BUDGET = 40.0  # 模型说错时去别的键里找，最多花这么久（秒）：实时游戏里一边摸一边会死
CLAIMED_BUDGET = 120.0  # 模型说到的那几个键一定量完：给得宽，只防卡死
SETTLE = 1.0  # 认出我以后等这么久再量下一个键（等认我那一下的动作做完）


@dataclass
class Effect:
    kind: str  # impulse / shrink / grow / move / none / unknown
    lift: float = 0.0  # 往上最多离原位多少像素
    air: float = 0.0  # impulse：离开到落回用了多久（秒）
    height: float = 1.0  # 高度是原来的几倍（按住那段的中位数）
    velocity: tuple[float, float] = (0.0, 0.0)  # move：每秒多少像素
    latency: float = 0.0  # 按键到开始变用了多久

    def words(self) -> str:
        return {"impulse": f"让我往上弹 {self.lift:.0f} 像素、{self.air:.2f} 秒落回",
                "shrink": f"让我变矮到 {self.height:.0%}",
                "grow": f"让我变高到 {self.height:.0%}",
                "move": f"让我每秒走 ({self.velocity[0]:.0f}, {self.velocity[1]:.0f}) 像素",
                "none": "没反应", "unknown": "没试出来（画面没在动）"}[self.kind]


@dataclass
class Trial:
    """一次按键实验：按键前后的跟踪、按键时刻、每帧的画面变化量。"""
    tracks: list[tk.Track]
    at: float
    energy: list[tuple[float, float]]  # (时间, 和上一帧比变了的像素比例)
    scene: float  # 按键后前景占比的最大值（和按键前学到的背景比）

    def live(self) -> bool:
        """按键前画面在动、按键后最后 FROZEN 秒也还在动：中途没停在结束画面。"""
        pre = [e for t, e in self.energy if t <= self.at]
        end = max((t for t, _ in self.energy), default=self.at)
        tail = [e for t, e in self.energy if t > end - FROZEN and t > self.at]
        return (len(pre) >= 3 and max(pre) > LIVE and end >= self.at + AFTER - FROZEN
                and bool(tail) and max(tail) > LIVE)

    def responders(self) -> list[tuple[float, tk.Track]]:
        """按键引起的：从按键那一刻照原来的动法往后推，WINDOW 秒里偏得远（多步预测残差）；
        对照是同一样东西在按键前同样长的一段里的偏离（自己当自己的对照，本来就一顿一顿、乱晃的东西偏离也大）。
        返回 [(偏离是对照的几倍, 跟踪)]，最明显的在前。"""
        if self.scene > SCENE:
            return []
        out = []
        for tr in self.tracks:
            post = tk.drift(tr, self.at, self.at + WINDOW)
            pre = tk.drift(tr, self.at - WINDOW, self.at)
            if post is None or pre is None or tk.updates(tr, self.at - WINDOW - 0.2, self.at - WINDOW) < 2:
                continue  # 对照段之前没跟到：不知道它本来怎么动
            b = tk.at_time(tr, self.at)
            assert b is not None
            need = max(MIN_PX * 2, MIN_SHARE * min(b[2], b[3]))
            if post >= need and post >= RATIO * max(pre, MIN_PX):
                out.append((post / max(pre, MIN_PX), tr))
        return sorted(out, key=lambda x: -x[0])

def effect(path: Sequence[tuple[float, Box]], me: Box, pressed_at: float, held: bool) -> Effect:
    """「我」按键前后的轨迹 → 效果。path：[(时间, 框)]；按键前本来就在走的（一直往左滚之类），先按原来的速度扣掉。"""
    before = [(t, b) for t, b in path if t <= pressed_at]
    vx = vy = 0.0
    if len(before) >= 3 and before[-1][0] > before[0][0]:  # 按键前几帧做直线拟合：截图时间有抖动
        ts = [t for t, _ in before]
        vx = float(np.polyfit(ts, [b[0] + b[2] / 2 for _, b in before], 1)[0])
        vy = float(np.polyfit(ts, [b[1] + b[3] / 2 for _, b in before], 1)[0])
    after = [(t - pressed_at, (b[0] - vx * (t - pressed_at), b[1] - vy * (t - pressed_at), b[2], b[3]))
             for t, b in path if t > pressed_at]
    if not after:
        return Effect("none")
    x0, y0, w0, h0 = me
    need = max(MIN_PX, MIN_SHARE * min(w0, h0))
    bottom0 = y0 + h0
    lifts = [(t, bottom0 - (b[1] + b[3])) for t, b in after]  # 脚底离原位往上多少
    heights = [b[3] / h0 for _, b in after]
    t_up = next((t for t, lift in lifts if lift >= need), None)
    top = max(lift for _, lift in lifts)
    if t_up is not None:
        down = next((t for t, lift in lifts if t > t_up and lift <= RETURN_NEAR * h0), None)
        if down is not None:  # 弹上去又落回来：起跳一类
            return Effect("impulse", lift=top, air=down - t_up, latency=t_up)
    if held:
        half = heights[len(heights) // 2:]
        ratio = statistics.median(half)
        if ratio < SHRINK or ratio > GROW:
            t_ch = next((t for t, b in after if abs(b[3] / h0 - 1) >= 1 - SHRINK), 0.0)
            return Effect("shrink" if ratio < SHRINK else "grow", height=ratio, latency=t_ch)
    t_b, b = after[-1]
    cx0, cy0 = x0 + w0 / 2, y0 + h0 / 2
    cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
    if t_b > 0 and max(abs(cx - cx0), abs(cy - cy0)) >= need:
        return Effect("move", lift=max(top, 0.0), velocity=((cx - cx0) / t_b, (cy - cy0) / t_b))
    return Effect("none")


def _near(a: Box, b: Box) -> bool:
    """两个框是同一样东西的前后两处：重叠，或中心离得不超过自己的大小。"""
    if tk.iou(a, b) >= 0.3:
        return True
    return math.hypot(a[0] + a[2] / 2 - b[0] - b[2] / 2, a[1] + a[3] / 2 - b[1] - b[3] / 2) <= max(a[2], a[3], b[2], b[3])


def candidates(guessed: Iterable[str | None]) -> list[str]:
    """要试的键：模型猜的在前，再加常用的；去重，不试会打断游戏的。"""
    out: list[str] = []
    for k in [*guessed, *COMMON]:
        k = (k or "").strip().lower()
        if k and k not in NEVER and "cmd" not in k and k not in out:
            out.append(k)
    return out


@dataclass
class Discovery:
    """摸键：grab / segment 同 contingency.probe；tap(键) 按一下，down(键) / up(键) 按住、松开。"""
    grab: Callable[[], tuple[object, float]]
    segment: Callable[[object], Iterable[tuple[Box, object]]]
    tap: Callable[[str], object]
    down: Callable[[str], object]
    up: Callable[[str], object]
    say: Callable[[str], object] = lambda text: None
    revive: Callable[[], object] = lambda: None  # 画面停住（游戏结束）时让它重新动起来：控制器自己的重开办法

    def _watch(self, tracker: tk.Tracker, frames: list[tuple[float, np.ndarray]],
               energy: list[tuple[float, float]], seconds: float) -> None:
        end = time.monotonic() + seconds
        seen = frames[-1][0] if frames else None
        while time.monotonic() < end:
            f, t = self.grab()
            if f is None or t == seen:
                continue
            seen = t
            tracker.step(t, self.segment(f))
            g = np.asarray(f)
            energy.append((t, frame_energy(frames[-1][1], g) if frames else 0.0))
            frames.append((t, g))

    def _trial(self, key: str, hold: float | None) -> Trial | None:
        """按键实验：先看 BEFORE 秒，按下 key（hold=None 按一下；否则按住 hold 秒再松开），一共看 AFTER 秒。
        画面停住了（游戏结束）先让它重新动起来再做一次；几次都不行返回 None。"""
        for _ in range(TRIES):
            tracker = tk.Tracker()
            frames: list[tuple[float, np.ndarray]] = []
            energy: list[tuple[float, float]] = []
            self._watch(tracker, frames, energy, BEFORE)
            at = time.monotonic()
            if hold is None:
                self.tap(key)
            else:
                self.down(key)
            try:
                self._watch(tracker, frames, energy, hold if hold is not None else 0.0)
            finally:
                if hold is not None:
                    self.up(key)
            self._watch(tracker, frames, energy, max(0.0, AFTER - (time.monotonic() - at)))
            pre = [g for t, g in frames if t <= at]
            post = [g for t, g in frames if t > at]
            trial = Trial(tracker.tracks, at, energy, foreground_share(pre, post))
            if trial.live():
                return trial
            self.say("  摸键：画面停住了（多半游戏结束了），先让它重新动起来再试")
            self.revive()
        return None

    def find_me(self, keys: Sequence[str], hints: Sequence[str] = ()) -> tuple[Box | None, str]:
        """对照实验认我：先试猜的键，再挨个键；每个键按住 HOLD_FIND 秒，看哪样东西被打断了原来的动法
        （按键后偏得远、按键前同样长的一段不偏）。连着 AGREE 次（可以是不同的键）都是同一样东西（这一次按键时
        它在上一次结束的地方附近），它就是我；一个键老没反应就换下一个键。返回 (我现在的框, 最后按的键)。"""
        # 几次不必是同一个键：只认方向变化的游戏（贪吃蛇）再按一下同一个方向什么也不变，掉头的键按了也不动；
        # 前后几次被打断的是同一样东西就够了
        chain: list[tk.Track] = []
        for k in dict.fromkeys([*hints, *keys]):
            misses = 0
            for _ in range(REPEATS):
                trial = self._trial(k, HOLD_FIND)
                if trial is None:
                    break
                got = trial.responders()
                self._dump(f"find-{k}", trial, picked=[tr.id for _, tr in got[:3]])
                if chain:
                    last = chain[-1].box
                    got = [(s, tr) for s, tr in got if (b := tk.at_time(tr, trial.at)) is not None and _near(b, last)]
                if not got:
                    misses += 1
                    if misses > REPEATS - AGREE:
                        self.say(f"  摸键：按 {k}：没有哪样东西被打断原来的动法")
                        break
                    continue
                chain.append(got[0][1])
                if len(chain) >= AGREE:
                    self.say(f"  摸键：连着 {len(chain)} 次（最后按的是 {k}），都是同一样东西被打断了原来的动法：它是我")
                    return chain[-1].box, k
            time.sleep(0.3)
        return None, ""

    def _dump(self, name: str, trial: Trial, **extra) -> None:
        """调试：把这一次按键前后的轨迹写到 self.dump_dir（没设就不写）。"""
        d = getattr(self, "dump_dir", None)
        if not d:
            return
        Path(d).mkdir(parents=True, exist_ok=True)
        (Path(d) / f"{time.strftime('%H%M%S')}-{name}.json").write_text(json.dumps(
            {"pressed_at": trial.at, "scene": trial.scene,
             "tracks": [{"id": tr.id, "path": [(t, list(b)) for t, b, _ in tr.path], "nis": tr.nis}
                        for tr in trial.tracks], **extra}))

    def measure(self, key: str, me: Box, held: bool) -> tuple[Effect, Box]:
        """按一下（held=False）或按住（True，按住 AFTER 秒）这个键，量「我」怎么变。返回 (效果, 量完以后我在哪)。"""
        trial = self._trial(key, AFTER if held else None)
        if trial is None:
            return Effect("unknown"), me
        tr = tk.nearest(trial.tracks, me, trial.at)
        self._dump(f"{key}-{'hold' if held else 'tap'}", trial, me=list(me), picked=tr.id if tr else None)
        if tr is None:
            return Effect("unknown"), me
        before = tk.at_time(tr, trial.at)
        assert before is not None
        got = effect([(t, b) for t, b, _ in tr.path], before, trial.at, held)
        return got, tr.box

    def run(self, keys: Sequence[str], known: dict | None = None, budget: float = BUDGET,
            hints: Sequence[str] = ()) -> dict[str, dict[str, Effect]]:
        """每个键按一下、按住各量一次（known 里量过的不再量）。返回 {键: {"tap": 效果, "hold": 效果}}。
        找到的「我」留在 self.me，下次接着用，不再重新找。"""
        out: dict[str, dict[str, Effect]] = {k: dict(v) for k, v in (known or {}).items()}
        todo = [(k, m) for k in keys for m in ("tap", "hold")
                if out.get(k, {}).get(m) is None or out[k][m].kind == "unknown"]
        if not todo:
            return out
        end = time.monotonic() + budget
        if getattr(self, "me", None) is None:
            self.me, _ = self.find_me(keys, hints)
            time.sleep(SETTLE)  # 认我那一下按键的动作（跳起来之类）做完再量：在半空按键量不准
            end = time.monotonic() + budget  # 认我花的时间（游戏死了要重来）不算在量键里
        if self.me is None:
            return out
        for k, mode in todo:
            if time.monotonic() > end:
                break
            got, self.me = self.measure(k, self.me, mode == "hold")
            out.setdefault(k, {})[mode] = got
            self.say(f"  摸键：{'按住' if mode == 'hold' else '按一下'} {k}：{got.words()}")
            time.sleep(max(0.3, got.air + 0.3) if got.kind == "impulse" else 0.3 if got.kind == "none" else 0.6)  # 弹起来的等它落回
        return out

    def verify(self, claims: Sequence[Claim], others: Sequence[str], known: dict | None = None,
               budget: float = BUDGET) -> tuple[dict[str, dict[str, Effect]], list[Verdict]]:
        """验证模型的说法（假设 → 验证 → 修正）：先只量说到的键；说错的，再在别的键里一个个找真有这个效果的。
        返回 (量到的表, 每条说法的结论)。"""
        claimed = list(dict.fromkeys(c.key for c in claims))
        table = self.run(claimed, known, CLAIMED_BUDGET, hints=claimed)  # 说到的键先都量完，再判对错
        end = time.monotonic() + budget  # 预算只管「说错了以后去别的键里找」
        verdicts = []
        for c in claims:
            if satisfies(c.want, table.get(c.key, {})):
                verdicts.append(Verdict(c, True, c.key))
                continue
            found = next((k for k in table if k != c.key and satisfies(c.want, table[k])), None)
            for k in others:
                if found or time.monotonic() > end:
                    break
                if k in table and all(m in table[k] and table[k][m].kind != "unknown" for m in ("tap", "hold")):
                    continue
                table = self.run([k], table, max(0.0, end - time.monotonic()), hints=claimed)
                if satisfies(c.want, table.get(k, {})):
                    found = k
            verdicts.append(Verdict(c, False, found))
        return table, verdicts


WANTS = {"up": "往上", "down": "往下 / 变矮", "left": "往左", "right": "往右"}


@dataclass(frozen=True)
class Claim:
    """模型的一条说法：按 key 会让我 want（up / down / left / right）。"""
    key: str
    want: str


@dataclass
class Verdict:
    claim: Claim
    ok: bool  # 说对了
    key: str | None  # 真有这个效果的键（说对了就是原来那个；说错了是找到的那个，没找到 None）

    def words(self) -> str:
        c = self.claim
        if self.ok:
            return f"模型说按「{c.key}」让我{WANTS[c.want]}：对"
        tail = f"真正是「{self.key}」，改用它" if self.key else "别的键里也没找到"
        return f"模型说按「{c.key}」让我{WANTS[c.want]}：按了不是这样，{tail}"


def satisfies(want: str, effects: dict[str, Effect]) -> bool:
    """量到的效果合不合这条说法：往上 = 弹起来或往上走；往下 = 变矮或往下走；左右 = 往那边走。"""
    for e in effects.values():
        vx, vy = e.velocity
        if want == "up" and (e.kind == "impulse" or (e.kind == "move" and vy < 0)):
            return True
        if want == "down" and (e.kind == "shrink" or (e.kind == "move" and vy > 0)):
            return True
        if want == "left" and e.kind == "move" and vx < 0:
            return True
        if want == "right" and e.kind == "move" and vx > 0:
            return True
    return False


def pick(table: dict[str, dict[str, Effect]], kind: str) -> tuple[str | None, Effect | None]:
    """效果是 kind 的那个键里最明显的：impulse 看按一下弹得最高，shrink 看按住缩得最矮。"""
    mode = "tap" if kind == "impulse" else "hold"
    hits = [(k, v[mode]) for k, v in table.items() if v.get(mode) is not None and v[mode].kind == kind]
    if not hits:
        return None, None
    best = max(hits, key=lambda h: h[1].lift) if kind == "impulse" else min(hits, key=lambda h: h[1].height)
    return best


def load(path: Path) -> dict[str, dict[str, Effect]]:
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return {k: {m: Effect(**{**e, "velocity": tuple(e.get("velocity", (0, 0)))}) for m, e in v.items()}
            for k, v in raw.get("keys", {}).items()}


def save(path: Path, table: dict[str, dict[str, Effect]], verdicts: Sequence[Verdict] = ()) -> None:
    """存这个游戏的键位表：量到的效果，和模型说法的核对结果（哪条对、哪条错、改成了哪个键）。"""
    path.write_text(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M"),
                                "keys": {k: {m: asdict(e) for m, e in v.items()} for k, v in table.items()},
                                "checked": [{"key": v.claim.key, "want": v.claim.want, "ok": v.ok, "use": v.key}
                                            for v in verdicts]},
                               ensure_ascii=False, indent=1))
