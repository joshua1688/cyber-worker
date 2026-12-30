"""视频的工具（video_download …）：参数写法的硬规矩。"""

from __future__ import annotations

import re
from collections.abc import Sequence

from cyber_worker.engine.planner.checks import form
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools.web import check_link_copied


@form("video_download")
def _video_download_form(tool: str, args: dict, s: Situation) -> dict:
    return check_link_copied(tool, args, s)  # 见过的网址写法不同、编码抄错一个字：换成见过的原样


CUTS_MAX = 20  # 一次口述最多剪几段
PAD_MAX = 600  # 剪下一段时前后最多各多留几秒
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


TO_THE_END = 1e6  # 没写到几秒为止：比任何视频都长


@form("video_find")
def _video_find_form(tool: str, args: dict, s: Situation) -> dict:
    """after / before / span 里写的是时间（「0:10」、秒数）：换成 time（从几秒到几秒），不拿时间去画面里找。"""
    out = dict(args)
    lo, hi = (seconds_of(out[k]) if out.get(k) not in (None, "") else None for k in ("after", "before"))
    for key, at in (("after", lo), ("before", hi)):
        if at is not None:
            out.pop(key)
    span = out.get("span")
    if lo is None and hi is None and isinstance(span, list) and len(span) == 2:
        ends = [seconds_of(x) for x in span]
        if None not in ends and max(x or 0.0 for x in ends) > 1:  # 比例最大是 1，更大的只能是秒
            (lo, hi), _ = ends, out.pop("span")
    if lo is None and hi is None:
        return out
    begin, end = lo or 0.0, hi if hi is not None else TO_THE_END
    if end <= begin:
        raise Rejected("video_find 的 before 要比 after 晚：写成从几分几秒到几分几秒")
    return {**out, "time": [begin, end]}


@form("video_edit")
def _video_edit_form(tool: str, args: dict, s: Situation) -> dict:
    """口述剪辑：cuts 里的时间换成秒（结束写 end = 剪到结尾）；only 只剪这几段；target 压到多长（秒）。
    clip / what：把一段剪下来（见 _clip_form）。"""
    if args.get("clips"):
        return _parts_form(args, s)
    if args.get("clip") or str(args.get("what") or "").strip():
        return _clip_form(args, s)
    args = {k: v for k, v in args.items() if k not in CLIP_KEYS}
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


_EVERY_ONE = re.compile(r"(?:全部|所有|每一|每个|都)[^，。；\n]{0,8}(?:找|挑|剪)|(?:找|挑|剪)[^，。；\n]{0,6}(?:全部|所有|每一)|"
                        r"所有[^，。；\n]{0,12}(?:片段|镜头|画面|部分)")  # 「全部找出来」「所有的打戏片段」
CLIP_KEYS = ("clip", "what", "pad_before", "pad_after", "clips")
PARTS_MAX = 10  # 一次最多剪成几条


SOURCE_SLACK = 1.0   # 和说过的时间差不到这么多秒算同一个（取整）
DERIVED_NEAR = 60.0  # 离说过的时间这么近、又对不上：多半是拿它加减出来的
_CLOCK_TIME = re.compile(r"\d+(?::\d{1,2}){1,2}(?:\.\d+)?")
_LENGTH = re.compile(r"(?:\d+\s*(?:小时|时))?\s*(?:\d+\s*(?:分钟|分))?\s*\d+(?:\.\d+)?\s*秒|\d+\s*(?:分钟|分)")
_GIVEN = re.compile(r"\[(\d+(?:\.\d+)?), (\d+(?:\.\d+)?)\]")  # video_find 交回来、让照抄进 clip 的精确起止：[[23.02, 24.1], …]
_HAN_DIGITS = {c: str(n) for n, c in enumerate("一二三四五六七八九十", 1)} | {"两": "2"}
_HAN = re.compile(r"(?<![一二两三四五六七八九十])([一二两三四五六七八九十])(?=\s*个?(?:小时|分钟|分|秒))")
_ROOM = re.compile(r"留|前后|前面|后面|之前|之后|两头|两边|多|加|秒|分钟")  # 说到前后多留几秒、凑多长
_ANY_NUMBER = re.compile(r"[\d一二两三四五六七八九十半]")


def _times_in(texts, pattern: re.Pattern) -> list[float]:
    """这些话里提到的时刻 / 时长（秒）；「五秒」「一分钟」也认。"""
    said = (_HAN.sub(lambda m: _HAN_DIGITS[m.group(1)], str(x)) for x in texts)
    return [t for x in said for m in pattern.findall(x) if (t := seconds_of(m.replace(" ", ""))) is not None]


def said_times(words: list[str], spans: Sequence[tuple[float, float | None]]) -> bool:
    """这几段的起止是不是用户话里给的时间（几分几秒、多少秒）。"""
    told = _times_in(words, _CLOCK_TIME) + _times_in(words, _LENGTH)
    return any(abs(x - t) <= SOURCE_SLACK for pair in spans for x in pair if x for t in told)


def _says_where(words: list[str], clips: list[list], lengths: list[float]) -> bool:
    """用户的话里有没有说是哪一截时间：提到了几点几分、clip 里的秒数，或者除了时长还有别的数字（第 2 处、后半段）。"""
    if _times_in(words, _CLOCK_TIME) or any(x in lengths for pair in clips for x in pair if x):
        return True
    return any(_ANY_NUMBER.search(_LENGTH.sub("", _HAN.sub(lambda m: _HAN_DIGITS[m.group(1)], w))) for w in words)


def _check_sourced(out: dict, s: Situation) -> None:
    """时间和秒数要有出处（用户说的、查到的、之前说过的），不能是模型拿旧时间加减、自己编的：
    多留几秒、凑总长由程序算，自己算进 clip 就会把不完整的旧起止当真。"""
    words = [s.task, *s.steers]
    every = [*words, *s.done, *s.notices, *(x for pair in s.history for x in pair)]
    moments = _times_in(every, _CLOCK_TIME)
    moments += [float(x) for line in (*s.done, *s.notices) for pair in _GIVEN.findall(line) for x in pair]
    known = moments + _times_in(every, _LENGTH)
    for t in (x for pair in out.get("clip") or [] for x in pair if x):
        if all(abs(t - k) > SOURCE_SLACK for k in known) and any(abs(t - k) <= DERIVED_NEAR for k in moments):
            raise Rejected(f"clip 里的 {t:g} 秒用户没说过、也没查到过，像是自己加减出来的。用户说的是内容就只写 what"
                           "（起止程序会找全），前后多留写 pad_before / pad_after，成片多长写 target，不要自己算进 clip")
    lengths = _times_in(words, _LENGTH)
    if out.get("clip") and "what" not in out and not _says_where(words, out["clip"], lengths):
        raise Rejected("用户没说几分几秒，说的是内容：what 写上这段是什么，程序会把它的开头和结尾找全")
    pads = [out[k] for k in ("pad_before", "pad_after") if k in out]
    if lengths and "target" not in out and any(p and p not in lengths for p in pads):
        said, made_up = ("、".join(f"{x:g}" for x in xs) for xs in (lengths, pads))
        raise Rejected(f"用户说的是 {said} 秒，没说要多留 {made_up} 秒。"
                       "说的是成片总长就写 target（前后补多少由程序定，不写 pad）；说的是多留几秒就照原样写 pad")


def _parts_form(args: dict, s: Situation) -> dict:
    """几段各剪成一条：每条都按「把一段剪下来」的规矩过一遍。"""
    parts = args["clips"]
    if not isinstance(parts, list) or not all(isinstance(x, dict) for x in parts):
        raise Rejected('clips 写成列表，每条 {what, clip}，如 [{"what": "开场白", "clip": [["0:10", "0:40"]]}]')
    if len(parts) > PARTS_MAX:
        raise Rejected(f"一次最多剪 {PARTS_MAX} 条，剩下的剪完再剪")
    if args.get("cuts"):
        raise Rejected("clips 是把几段各剪成一条，cuts 是把一段剪掉，一次只写一样")
    out = []
    for n, part in enumerate(parts, 1):
        if not part.get("clip") and not str(part.get("what") or "").strip():
            raise Rejected(f"clips 第 {n} 条要写 what（这段的内容）或 clip（几分几秒）")
        one = _clip_form({**part, "path": args.get("path", "")}, s)
        out.append({k: v for k, v in one.items() if k != "path"})
    return {"path": args.get("path", ""), "clips": out}


def _clip_form(args: dict, s: Situation) -> dict:
    """把一段剪下来：clip 只要哪几段，what 这段的内容叫什么，pad_before / pad_after 用户要前后多留的秒数（没说就不留），
    target 成片总长（前后没说死的那头由程序分）。"""
    if args.get("cuts"):
        raise Rejected("clip / what 是把一段剪下来，cuts 是把一段剪掉，一次只写一样：只要哪段就写 clip / what，不用再写 cuts")
    out = {"path": args.get("path", "")}
    if what := str(args.get("what") or "").strip():
        out["what"] = what
        if not args.get("clip") and not args.get("target") and _EVERY_ONE.search(" ".join([s.task, *s.steers])):
            raise Rejected("用户要的是全部找出来：只写 what 只会剪最像的一处。先用 video_find 找全（count 写 -1），"
                           "再把找到的每一处写进 clip")
    if args.get("clip"):
        out["clip"] = _spans(args["clip"], "clip")
    for key in ("pad_before", "pad_after"):
        if args.get(key) in (None, ""):
            continue
        sec = seconds_of(args[key])
        if sec is None or not 0 <= sec <= PAD_MAX:
            raise Rejected(f"认不出 {key}「{args[key]}」：写要多留的秒数，0 到 {PAD_MAX}")
        out[key] = sec
    if args.get("target") not in (None, "", 0):
        target = seconds_of(args["target"])
        if target is None or target < 1:
            raise Rejected(f"认不出成片要多长「{args['target']}」：写秒数或「1分钟」「1:00」这样的")
        if len(out.get("clip") or []) > 1:
            raise Rejected("要凑够总长时 clip 一次只能写一段")
        said = _times_in([s.task, *s.steers], _LENGTH)  # 有总长时，用户没说的那头由程序分，模型自己填的不算
        out = {k: v for k, v in out.items() if k not in ("pad_before", "pad_after") or v in said}
        if "pad_before" in out and "pad_after" in out:
            raise Rejected("前后各留几秒都定了，总长就定了：target 和 pad_before / pad_after 最多写其中一头")
        out["target"] = target
    if not _ROOM.search(" ".join([s.task, *s.steers])):  # 用户没提前后多留：模型自己加的不算
        out = {k: v for k, v in out.items() if k not in ("pad_before", "pad_after")}
    _check_sourced(out, s)
    return out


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
