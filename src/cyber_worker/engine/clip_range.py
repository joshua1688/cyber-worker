"""把「某某那一段」的开头和结尾找准（temporal boundary refinement）。

给的是内容（「小乌咔哇那段」）和大概的时刻，要的是这段内容从出现到换走的完整起止。两条路：
- from_steps：助手自己的录像有操作记录（run trace）：模型看每一步想了什么、做了什么，
  挑出「换到它」和「离开它」的两步；
- from_frames：别的视频：从大概的时刻往两头每隔几秒看一张画面，模型说哪些还是同一段，直到换成别的。
locate 在这之前：连大概在哪都不知道时，整个视频每隔几秒取一张画面，按描述找到它。
share 另管一件事：成片要凑够多长时，这段前后各多留几秒由模型看着画面分。
两条路都只把边界圈进一小段时间（Edge），真正换画面的那一刻由程序在里面量（automation/media/frame_probe）。
"""
from __future__ import annotations

import io
import json
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from PIL import Image

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

STEP_PAD = 0.5       # 一步动手的时间前后各放宽多少秒去量换画面的那一刻
PROBE_STEP = 3.0     # 往两头看：每隔几秒一张
PROBE_SHEET = 12     # 一次给模型看几张
ANCHOR_SPAN = 9.0    # 已经知道的那截有这么多秒：给模型看里面几处的画面，不只看中间一张
PROBE_SHEETS = 10    # 一头最多看几次（再长就停在看到的最远处）
TEXT_MAX = 160       # 一步的想法、动作各给这么多字
SUMMARY_MAX = 1500   # 总结给这么多字
ASK_SECONDS = 180

STEPS_ASK = """这是一段录像的操作记录：助手一步步操作，每一步先看着当时的画面想（想），再动手（做），动手以后画面才变。
用户要把「{what}」这一段从录像里完整剪下来。{near}

{steps}
{summary}
先找哪几步的「想」或「做」里说到了它。用户的叫法可能有错字、同音字、顺序颠倒，或者只是描述，按意思和读音对；
对得上的照记录里的原文抄下它的名字。再定两步：
- enter：哪一步动手以后，画面换到了「{what}」。注意：某一步的「想」里说到它已经在屏幕上了，说明是更前面的一步把它换出来的。
  录像一开始就是它，写 0。
- leave：哪一步动手以后，画面离开「{what}」、换成了别的。在它里面点开评论、弹窗、详情，再关掉，都还算它这一段：
  关掉以后屏幕上又是它，不算离开；
  后面真正翻到、打开别的内容的那一步才是。
  一直到录像结束都是它，写 -1。
记录里没有一步说到它，seen 写 []，enter、leave 写 null，不要硬猜。
只回答 JSON，按这个顺序写：{{"name": "记录里它的名字，照抄", "seen": [它在屏幕上时的步骤号], "enter": 步骤号,
"next": "离开以后屏幕上换成了什么；一直到结束都是它就写空", "leave": 步骤号}}"""

FRAMES_ASK = """用户要把视频里的「{what}」这一段完整剪下来。第 1 张图是这一段里的 {k} 个画面
（它自己也会换镜头、换场景、循环着放）。
第 2 张图是它{side}的 {n} 个画面拼成的网格图，按时间先后排，每格左上角是编号，右下角是时间。
哪些格子还属于同一段？同一件内容换了镜头、从头又放一遍，或者上面盖了评论、弹窗、详情，都还算同一段；换成了别的内容就不算。
画面上写着作者、标题、文案的，那些字没变就还是同一段。
只回答 JSON：{{"same": [还属于这一段的编号]}}，都不属于就 {{"same": []}}"""

SCAN_STEP = 3.0      # 整个视频找一遍：每隔几秒一张
SCAN_SHEET = 16      # 一次给模型看几张
SCAN_SHEETS = 12     # 最多看几次（长视频就隔得远一点）
SCAN_PARALLEL = 3    # 几张网格图同时问
SCAN_JOIN = 3.5      # 对得上的两张隔不到几格算同一段
LOCATE_MIN = 0.6     # 模型给的分低于这个不算

LOCATE_ASK = """用户记得视频里有一段：「{what}」，要找到它在哪。图是从视频里每隔几秒取的 {n} 个画面拼成的网格图，
按时间先后排，每格左上角是编号，右下角是时间。先逐格看清楚：是什么人（大概多大、穿什么）、在做什么、在哪里，再和用户说的比。
用户是凭印象说的，年纪、称呼、心情可能不准，要紧的是人物和动作对得上；只有一点沾边（也有小孩、也在户外）、做的事不一样，不算。
只回答 JSON：{{"hits": [{{"n": 编号, "see": "这格里是谁在做什么", "score": 0到1有多像}}]}}，没有就 {{"hits": []}}"""

RERANK_MAX = 6       # 最多几处候选摆在一起比
SAME_GAP = 45.0      # 两处是同一段时，中间最多隔多少秒没认出来
RERANK_ASK = """用户记得视频里有一段：「{what}」。图里是 {n} 处可能的地方，一行是一处，每行 3 个画面按时间先后排，
左上角的编号是第几处，右下角是时间。先逐处写清楚：主角是谁、几个人、正在做什么动作，再挑哪一处最像用户说的。
动作要真的对得上：说跳舞，就要看得出在跳舞、摆动作，不是跑、走、站着；说一个人，就不是一群人。
还有哪几处和挑中的其实是同一段内容（同一个人、同样的衣服和场景，只是前后隔了一会儿，或上面盖了评论、弹窗），写进 same。
只回答 JSON，按这个顺序写：{{"each": ["第1处是谁在做什么", …], "best": 编号, "same": [编号]}}；一处都不像，best 写 0"""

SHARE_MIN = 0.2      # 分的时候每一头至少占几成
SHARE_SHEET = 6      # 分前后各留几秒时，一头给模型看几张

SHARE_ASK = """用户要一条 {length:g} 秒的视频，里面必须完整保留「{what}」这一段（{start:.1f}–{end:.1f} 秒，共 {size:.1f} 秒）。
还差 {spare:.1f} 秒，用这段前面和后面紧挨着的画面补。
图是前后的画面拼成的网格图，按时间先后排，每格左上角是编号、右下角是时间：{legend}
前面留几秒、后面留几秒合适？看哪一头的内容和这一段更有关系、更能把来龙去脉交代清楚，就多留；
两头都只是不相干的内容，就前面少留一点做引子，其余给后面。前面最少 {low:.1f} 秒、最多 {high:.1f} 秒，剩下的都给后面。
只回答 JSON：{{"before": 前面留的秒数, "why": "一句话说为什么，不提格子和编号"}}"""

STILL = ("你写的 next 还是它自己，说明那一步没有离开它（多半只是关掉了评论或弹窗）。往后找真正换成别的内容的那一步；"
         "后面再没有换过，leave 写 -1、next 写空。照同样的格式重新回答完整的 JSON。")


@dataclass(frozen=True)
class Edge:
    """一头的边界在 lo–hi 秒之间；first：取里面第一下大变化（操作引起的），否则取最大的一下。
    量不出变化时就用 fallback。"""
    lo: float
    hi: float
    fallback: float
    first: bool = False


@dataclass(frozen=True)
class Extent:
    """一段内容的两头；None = 到视频的开头 / 结尾。"""
    start: Edge | None
    end: Edge | None


def _clock(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def _num(v) -> float:
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def _step_edge(step: dict) -> Edge:
    t = float(step["t"])  # 记录里的时刻是想完、开始动手的那一刻
    return Edge(max(0.0, t - STEP_PAD), t + _num(step.get("act_s")) + STEP_PAD, t, True)


def _still_there(raw: dict) -> bool:
    name, after = str(raw.get("name") or "").strip(), str(raw.get("next") or "").strip()
    return bool(name and after) and (name in after or after in name)


def from_steps(llm: LLM, what: str, steps: Sequence[dict], near: tuple[float, float] | None = None,
               summary: str = "") -> Extent | None:
    """按操作记录找这段内容的两头；记录里认不出来是 None。near：大概在几秒到几秒（可能不全）；
    summary：那件事做完时的总结，用户按内容描述时靠它对上是哪一个。"""
    timed = [s for s in steps if s.get("t") is not None]
    if not timed:
        return None
    rows = "\n".join(f"{i}. {_clock(float(s['t']))} 想：{str(s.get('think') or '')[:TEXT_MAX]}"
                     f"｜做：{str(s.get('did') or s.get('tool') or '')[:TEXT_MAX]}" for i, s in enumerate(timed, 1))
    hint = f"大概在 {_clock(near[0])}–{_clock(near[1])}（不一定准、也可能只是其中一小截）。" if near else ""
    told = f"\n做完时的总结（只用来对上用户说的是哪一个）：{summary[:SUMMARY_MAX]}\n" if summary else ""
    ask = [Message("user", STEPS_ASK.format(what=what, near=hint, steps=rows,
                                                             summary=told))]
    raw = ask_json(llm, ask, max_seconds=ASK_SECONDS, temperature=0)
    if isinstance(raw, dict) and raw.get("leave") != -1 and _still_there(raw):  # 离开以后还是它：没真离开，再定一次
        raw = ask_json(llm, [*ask, Message("assistant", json.dumps(raw, ensure_ascii=False)), Message("user", STILL)],
                       max_seconds=ASK_SECONDS, temperature=0)
    if not isinstance(raw, dict):
        return None
    enter, leave = raw.get("enter"), raw.get("leave")
    if not isinstance(enter, int) or not isinstance(leave, int):
        return None
    # 说到它的那几步要真写着这个名字，而且都在它出现之后、离开那一步为止：对不上就是猜的，不用
    name, last = str(raw.get("name") or "").strip(), len(timed) if leave == -1 else leave
    seen = [n for n in raw.get("seen") or [] if isinstance(n, int) and 1 <= n <= len(timed)]
    named = [n for n in seen if name and name in f"{timed[n - 1].get('think')}{timed[n - 1].get('did')}"]
    if not named or not all(enter < n <= last for n in named):
        return None
    if not 0 <= enter <= len(timed) or not (leave == -1 or enter < leave <= len(timed)):
        return None
    return Extent(_step_edge(timed[enter - 1]) if enter else None, None if leave == -1 else _step_edge(timed[leave - 1]))


def _sheet(pics: list[bytes], times: list[float], compose: Callable[..., Image.Image]) -> bytes:
    buf = io.BytesIO()
    compose([Image.open(io.BytesIO(p)) for p in pics], list(range(1, len(pics) + 1)), times=times).save(
        buf, "JPEG", quality=85)
    return buf.getvalue()


ALIKE_SAMPLES = 12  # 判断画面分不分得出内容时，在整个视频里均匀取几张
ALIKE = 20.0  # 缩成 16×16 灰度后平均差多少以内算画面差不多（实测对着镜头讲的 8–14，换景的 40 以上）


def looks_alike(near: tuple[float, float], duration: float, anchors: list[bytes],
                grab: Callable[[list[float]], list[bytes]]) -> bool:
    """这一段和视频别处的画面差不多（一个人对着镜头从头讲到尾）：内容在话里，看画面找不出从哪开始、到哪结束。"""
    def small(jpeg: bytes) -> np.ndarray:
        return np.asarray(Image.open(io.BytesIO(jpeg)).convert("L").resize((16, 16)), dtype=float)

    away = [t for k in range(ALIKE_SAMPLES) if not near[0] <= (t := round((k + 0.5) * duration / ALIKE_SAMPLES, 2)) <= near[1]]
    if len(away) < ALIKE_SAMPLES // 3:
        return False  # 这一段几乎占满了视频：没有别处可比
    mine = [small(x) for x in anchors]
    diffs = [min(float(np.abs(small(x) - m).mean()) for m in mine) for x in grab(away)]
    return bool(diffs) and float(np.median(diffs)) < ALIKE


def from_frames(llm: LLM, what: str, near: tuple[float, float], duration: float,
                grab: Callable[[list[float]], list[bytes]], compose: Callable[..., Image.Image],
                stop: Callable[[], bool] = lambda: False) -> Extent | None:
    """从 near 往两头看画面，找内容换掉的地方。grab(时刻们) → 每个时刻的画面（JPEG）；模型答不上来是 None。"""
    size = near[1] - near[0]
    inside_at = [round(near[0] + size * k, 2) for k in ((0.1, 0.37, 0.63, 0.9) if size >= ANCHOR_SPAN else (0.5,))]
    anchors = grab(inside_at)
    if not anchors:
        return None
    if looks_alike(near, duration, anchors, grab):
        return None
    anchor = _sheet(anchors, inside_at[:len(anchors)], compose) if len(anchors) > 1 else anchors[0]

    def walk(at: float, way: int) -> tuple[bool, Edge | None]:
        """从 at 往一头走：(问成了没有, 边界)；走到视频尽头边界是 None。"""
        inside = at
        for _ in range(PROBE_SHEETS):
            if stop():
                return False, None
            times = [t for k in range(1, PROBE_SHEET + 1) if 0 <= (t := round(inside + way * k * PROBE_STEP, 2)) < duration]
            if not times:
                return True, None
            shown = sorted(times)
            pics = grab(shown)
            if len(pics) != len(shown):
                return False, None
            ask = FRAMES_ASK.format(what=what, side="前面" if way < 0 else "后面", n=len(shown), k=len(anchors))
            raw = ask_json(llm, [Message("user", ask, (anchor, _sheet(pics, shown, compose)))], max_seconds=ASK_SECONDS,
                           temperature=0)
            if not isinstance(raw, dict) or not isinstance(raw.get("same"), list):
                return False, None
            same = {shown[n - 1] for n in raw["same"] if isinstance(n, int) and 1 <= n <= len(shown)}
            for i, t in enumerate(times):  # 由近到远，连着两张不是才算离开：单独一张多半是看走眼
                if t in same:
                    inside = t
                elif i + 1 < len(times) and times[i + 1] not in same:
                    return True, Edge(min(inside, t), max(inside, t), inside)
        return True, Edge(inside, inside, inside)

    ok_start, start = walk(near[0], -1)
    ok_end, end = walk(near[1], 1) if ok_start else (False, None)
    return Extent(start, end) if ok_start and ok_end else None


def locate(llm: LLM, what: str, duration: float, grab: Callable[[list[float]], list[bytes]],
           compose: Callable[..., Image.Image], stop: Callable[[], bool] = lambda: False,
           ) -> list[tuple[float, float]]:
    """整个视频每隔几秒看一张画面，找「what」出现在哪几段：最像的排第一；没有是空的。"""
    step = max(SCAN_STEP, duration / (SCAN_SHEET * SCAN_SHEETS))
    every = [round((k + 0.5) * step, 2) for k in range(int(duration / step))]
    seen: dict[float, float] = {}

    def look(shown: list[float]) -> None:
        if stop():
            return
        pics = grab(shown)
        if len(pics) != len(shown):
            return
        ask = LOCATE_ASK.format(what=what, n=len(shown))
        raw = ask_json(llm, [Message("user", ask, (_sheet(pics, shown, compose),))], max_seconds=ASK_SECONDS, temperature=0)
        for h in (raw.get("hits") or [] if isinstance(raw, dict) else []):
            if isinstance(h, dict) and isinstance(n := h.get("n"), int) and 1 <= n <= len(shown):
                score = min(1.0, _num(h.get("score")))
                if score >= LOCATE_MIN:
                    seen[shown[n - 1]] = score

    with ThreadPoolExecutor(SCAN_PARALLEL) as pool:
        list(pool.map(look, [every[i:i + SCAN_SHEET] for i in range(0, len(every), SCAN_SHEET)]))
    if stop():
        return []
    groups: list[list[float]] = []
    for t in sorted(seen):
        if groups and t - groups[-1][-1] <= SCAN_JOIN * step:
            groups[-1].append(t)
        else:
            groups.append([t])
    groups.sort(key=lambda g: (-max(seen[t] for t in g), -len(g)))
    places = [(g[0], g[-1]) for g in groups]
    return _rerank(llm, what, places, grab, compose) if len(places) > 1 else places


def _rerank(llm: LLM, what: str, places: list[tuple[float, float]], grab: Callable[[list[float]], list[bytes]],
            compose: Callable[..., Image.Image]) -> list[tuple[float, float]]:
    """几处候选摆在一起比（rerank）：分开看时打的分互相比不了。最像的排第一，和它其实是同一段的并进去；问不成照原来的顺序。"""
    rows = sorted(places[:RERANK_MAX])
    times = [round(a + (b - a) * k, 2) for a, b in rows for k in (0.1, 0.5, 0.9)] if rows else []
    pics = grab(times)
    if len(pics) != len(times):
        return places
    buf = io.BytesIO()
    compose([Image.open(io.BytesIO(p)) for p in pics], [i // 3 + 1 for i in range(len(pics))], times=times, cols=3).save(
        buf, "JPEG", quality=85)
    raw = ask_json(llm, [Message("user", RERANK_ASK.format(what=what, n=len(rows)), (buf.getvalue(),))],
                   max_seconds=ASK_SECONDS, temperature=0)
    best = raw.get("best") if isinstance(raw, dict) else None
    if best == 0:
        return []
    if not isinstance(raw, dict) or not isinstance(best, int) or not 1 <= best <= len(rows):
        return places
    same = {n for n in raw.get("same") or [] if isinstance(n, int)} | {best}
    first = last = best
    while first - 1 in same and rows[first - 1][0] - rows[first - 2][1] <= SAME_GAP:  # 中间隔着别的内容的不并
        first -= 1
    while last + 1 in same and last < len(rows) and rows[last][0] - rows[last - 1][1] <= SAME_GAP:
        last += 1
    merged = rows[first - 1:last]
    return [(merged[0][0], merged[-1][1]), *(p for p in places if p not in merged)]


def share(llm: LLM | None, what: str, span: tuple[float, float], length: float, duration: float,
          grab: Callable[[list[float]], list[bytes]], compose: Callable[..., Image.Image]) -> tuple[float, float, str]:
    """凑够 length 秒：span 前后各多留几秒，(前, 后, 为什么)。模型只分，总长和不超出片头片尾由程序保证；
    问不成就两头平分。span 已经够长是 (0, 0, "")。"""
    start, end = span
    spare = min(length, duration) - (end - start)
    if spare <= 0:
        return 0.0, 0.0, ""
    low, high = max(0.0, spare - (duration - end)), min(spare, start)
    both = spare * SHARE_MIN  # 两头都留一点，除非那头没有这么多
    low, high = min(high, max(low, both)), max(low, min(high, spare - both))
    before, why = spare / 2, ""
    if llm is not None and high - low >= 1:
        gap = spare / SHARE_SHEET
        ahead = [t for k in range(SHARE_SHEET, 0, -1) if (t := round(start - k * gap, 2)) >= 0]
        behind = [t for k in range(1, SHARE_SHEET + 1) if (t := round(end + (k - 0.5) * gap, 2)) < duration]
        pics = grab(ahead + behind)
        if pics and len(pics) == len(ahead + behind):
            legend = f"前 {len(ahead)} 格是它前面的，后 {len(behind)} 格是它后面的。"
            ask = SHARE_ASK.format(length=length, what=what or "用户要的", start=start, end=end, size=end - start, spare=spare,
                                   legend=legend, low=low, high=high)
            raw = ask_json(llm, [Message("user", ask, (_sheet(pics, ahead + behind, compose),))], max_seconds=ASK_SECONDS)
            value = raw.get("before") if isinstance(raw, dict) else None
            if isinstance(raw, dict) and isinstance(value, int | float):
                before, why = float(value), str(raw.get("why") or "").strip()[:120]
    before = min(high, max(low, before))
    return round(before, 2), round(spare - before, 2), why
