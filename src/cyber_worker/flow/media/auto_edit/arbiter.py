"""压到目标时长时由模型裁决每一段删不删（content-aware trimming）。

程序把视频分成一段一段（助手的录像按执行记录一步一段：想了什么、做了什么；有人说话的按整句），
连同「剪后现在多长、要压到多长、还差多少秒」和每段在剪后还占几秒交给模型：
每段判 drop（确定是废话、多余、重复、白等、没成又重来的）/ keep（有用：交代、关键操作、结论）/ unsure（拿不准）。
确定的直接删；拿不准的、而且删了才够时长的，交给上层问用户。时间账由程序算，模型只判内容。
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

from .condense import kept_in, units
from .plan import Plan

DROP, KEEP, UNSURE = "drop", "keep", "unsure"
BATCH = 80          # 一次请模型判多少段
TEXT_MAX = 120      # 每段内容最多给模型看多少字
WHY_MAX = 10        # 理由最多几个字
SHOWN = 3           # 问用户时最多列几段拿不准的

ASK = """你在帮人把一段视频剪短。下面是视频按先后分好的每一段：编号、在原片里的时间、剪完后这段还占几秒、内容。
对每一段做裁决：
- drop：确定是多余的：废话、重复前面的、跑题、客套铺垫、白等着什么都没做、做错了又重来的那几次、反复在一个地方打转
- keep：有用的：交代要做什么、关键的操作和结果、结论；开头的交代和结尾的结果一般要留
- unsure：拿不准删了会不会丢掉重要的东西
每段只看它自己在做的事：做一件新的事（看一道新题、打开新页面）第一次做是新的，不算重复，哪怕每道题的做法都一样；
只有同一件事又做了一遍（同一道题看了又看、试了又试）才算重复，留最后做成的那次，前面的删。
最后交代结果的那段一定留。剪后占 0 秒的段删不删都一样，写 keep。
结合时间来判：要省的秒数够了，可有可无的就留着；还差很多，就把确定多余的都删掉。拿不准就写 unsure，不要硬猜。
why 写不超过 8 个字的理由（如：重复、白等、失败重来、跑题、关键结果）。
只回 JSON：{"cuts": [{"i": 编号, "do": "drop|keep|unsure", "why": "理由"}]}"""


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def segments(sentences: list[dict], trace: dict | None, duration: float) -> list[dict]:
    """要裁决的段：有执行记录按每一步（到下一步开始为止），否则按整句；都没有就没有。"""
    steps = sorted((s for s in (trace or {}).get("steps") or [] if s.get("t") is not None), key=lambda s: s["t"])
    if steps:
        out = []
        for k, s in enumerate(steps):
            end = float(steps[k + 1]["t"]) if k + 1 < len(steps) else duration
            what = " → ".join(x for x in (str(s.get("think") or ""), str(s.get("did") or "")) if x)
            if s.get("ok") is False:
                what += "（没成）"
            out.append({"start": float(s["t"]), "end": max(float(s["t"]), end), "text": what or str(s.get("tool") or "")})
        return out
    return units(sentences) if sentences else []


def judge(segs: list[dict], p: Plan, target: float, about: str, ask: Callable[[str, str], dict | None] | None,
          keep: Sequence[tuple[float, float]] = ()) -> list[tuple[str, str]]:
    """每段的 (裁决, 理由)。问不到模型的一律 keep（不确定就不删）；用户说要留的段一律 keep。"""
    out = [(KEEP, "")] * len(segs)
    if ask is None or not segs:
        return _kept(out, segs, keep)
    shown = [kept_in(p, s["start"], s["end"]) for s in segs]
    head = (f"原片 {_clock(p.duration)}，按停顿、空闲剪过后现在 {_clock(p.kept)}，要压到 {_clock(target)}，"
            f"还要再省 {max(0, round(p.kept - target))} 秒。" + (f"\n视频讲的是：{about}" if about else ""))
    for start in range(0, len(segs), BATCH):
        part = segs[start:start + BATCH]
        lines = "\n".join(f"[{start + k + 1}] {_clock(s['start'])}–{_clock(s['end'])} 占 {shown[start + k]:.0f} 秒："
                          f"{s['text'][:TEXT_MAX]}" for k, s in enumerate(part))
        try:
            got = ask(ASK, f"{head}\n\n{lines}")
        except Exception:  # noqa: BLE001 —— 问不到模型：这批都留
            got = None
        for row in (got or {}).get("cuts") or []:
            try:
                i, do = int(row["i"]) - 1, str(row.get("do") or "").strip().lower()
            except (KeyError, TypeError, ValueError):
                continue
            if start <= i < start + len(part) and do in (DROP, KEEP, UNSURE):
                out[i] = (do, str(row.get("why") or "")[:WHY_MAX])
    return _kept(out, segs, keep)


def _kept(out: list[tuple[str, str]], segs: list[dict], keep: Sequence[tuple[float, float]]) -> list[tuple[str, str]]:
    return [(KEEP, "你说留着") if any(a < s["end"] and b > s["start"] for a, b in keep) else v
            for v, s in zip(out, segs, strict=True)]


def marks(verdicts: list[tuple[str, str]], decided: bool) -> list[tuple[int, str]]:
    """换成 condense.choose 用的 (分数, 理由)：drop 1、unsure 3（用户已经挑过 = 留，5）、keep 5。"""
    return [(1 if v == DROP else 5 if v == KEEP or decided else 3, why) for v, why in verdicts]


def unsure_rows(segs: list[dict], verdicts: list[tuple[str, str]], p: Plan) -> list[dict]:
    """拿不准的几段（问用户用）：剪后占得多的在前。"""
    rows = [{"from": round(s["start"], 1), "to": round(s["end"], 1), "text": s["text"][:TEXT_MAX], "why": why,
             "save": round(kept_in(p, s["start"], s["end"]), 1)}
            for s, (v, why) in zip(segs, verdicts, strict=True) if v == UNSURE]
    return sorted(rows, key=lambda r: -r["save"])[:SHOWN]
