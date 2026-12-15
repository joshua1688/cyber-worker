"""视频的工具（video_download …）：参数写法的硬规矩。"""

from __future__ import annotations

import re

from cyber_worker.engine.planner.checks import form
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools.web import check_link_copied


@form("video_download")
def _video_download_form(tool: str, args: dict, s: Situation) -> dict:
    return check_link_copied(tool, args, s)  # 见过的网址写法不同、编码抄错一个字：换成见过的原样


CUTS_MAX = 20  # 一次口述最多剪几段
TARGET_MIN = 10  # 压到多长：至少这么多秒

_CLOCK = re.compile(r"^(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)$")  # 1:20、01:02:03、1:20.5
_WORDS = re.compile(r"^(?:(\d+(?:\.\d+)?)\s*(?:小时|时|h))?\s*(?:(\d+(?:\.\d+)?)\s*(?:分钟|分|m|min))?\s*"
                    r"(?:(\d+(?:\.\d+)?)\s*(?:秒钟|秒|s|sec))?$", re.I)
END_WORDS = {"end", "结尾", "最后", "末尾", "完"}


def seconds_of(value) -> float | None:
    """「80」「1:20」「01:02:03」「1分20秒」「2分钟」→ 秒；认不出是 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    if m := _CLOCK.match(text):
        h, mi, se = m.groups()
        return int(h or 0) * 3600 + int(mi) * 60 + float(se)
    if text and (m := _WORDS.match(text)) and any(m.groups()):
        h, mi, se = (float(x or 0) for x in m.groups())
        return h * 3600 + mi * 60 + se
    return None


@form("subtitle_stack")
def _subtitle_stack_form(tool: str, args: dict, s: Situation) -> dict:
    """叠字幕图：from / to 换成秒；没时间也没引台词就不知道做哪几句。"""
    out = dict(args)
    for key in ("from", "to"):
        if out.get(key) in (None, ""):
            out.pop(key, None)
            continue
        sec = seconds_of(out[key])
        if sec is None:
            raise Rejected(f"认不出 {key} 的时间「{out[key]}」：写秒数或 8:46 这样的")
        out[key] = sec
    if "from" not in out and not str(out.get("said") or "").strip():
        raise Rejected("subtitle_stack 要写 from（大概几分几秒）或 said（用户引的台词），至少一个")
    if "to" in out and "from" not in out:
        out["from"] = out.pop("to")
    return out


@form("video_edit")
def _video_edit_form(tool: str, args: dict, s: Situation) -> dict:
    """口述剪辑：cuts 里的时间换成秒（结束写 end = 剪到结尾）；only 只剪这几段；target 压到多长（秒）。"""
    if args.get("target") not in (None, "", 0):
        target = seconds_of(args["target"])
        if target is None or target < TARGET_MIN:
            raise Rejected(f"认不出要压到多长「{args['target']}」：写秒数或「5分钟」「5:00」这样的，至少 {TARGET_MIN} 秒")
        args = {**args, "target": target, "only": False}  # 要压到多长就得自动剪，不能只剪口述的几段
    else:
        args = {k: v for k, v in args.items() if k not in ("target", "limit", "force", "keep", "decided")}
    if args.get("keep"):
        args = {**args, "keep": [[a, b] for a, b in _spans(args["keep"], "keep")]}
    raw = args.get("cuts")
    if not raw:
        return {k: v for k, v in args.items() if k not in ("cuts", "only")}
    cuts = _spans(raw, "cuts")
    return {**args, "cuts": cuts, "only": bool(args.get("only", True)) and "target" not in args}


def _spans(raw, field: str) -> list[list]:
    """[[开始, 结束], …] 里的时间换成秒（结束写 end = 到结尾，给 None）。"""
    if not isinstance(raw, list) or len(raw) > CUTS_MAX:
        raise Rejected(f"{field} 要写成列表，每段 [开始, 结束]，最多 {CUTS_MAX} 段")
    cuts = []
    for one in raw:
        pair = [one.get("from"), one.get("to")] if isinstance(one, dict) else one
        if not isinstance(pair, list) or len(pair) != 2:
            raise Rejected(f"{field} 里每段写成 [开始, 结束]，如 [\"1:20\", \"end\"]")
        to_end = pair[1] in (None, "") or str(pair[1]).strip().lower() in END_WORDS
        a = seconds_of(pair[0] if pair[0] not in (None, "") else 0)
        b = None if to_end else seconds_of(pair[1])
        if a is None or (b is None and not to_end):
            raise Rejected(f"认不出 {field} 里的时间「{pair[0]}」「{pair[1]}」：写秒数或 1:20 这样的")
        if b is not None and b <= a:
            raise Rejected(f"{field} 里「{pair[0]}」到「{pair[1]}」结束不比开始晚：开始写前面、结束写后面")
        cuts.append([a, b])
    return cuts
