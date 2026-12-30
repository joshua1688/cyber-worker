"""用户说的是哪个视频（entity resolution）：名字记不全、打错字、只说内容，都到视频库和助手的录像里认。

按可信程度一层一层看，哪一层先有对上的就用哪一层：名字一样 → 名字里有这几个字 → 读音一样 → 内容里提到 → 读音、字形接近。
那一层只有一个就是它；有好几个就都交出去，由用户挑，程序不替他选。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from cyber_worker.automation.media import library
from cyber_worker.engine import fuzzy

LISTED = 5   # 对上好几个时列几个
RECENT = 5   # 一个都不像时列最近的几个
CLOSE = 4.0  # 接近的那一层：比最像的那个低不到这么多分才算一样像
DOWNLOADED, RECORDED, ANALYSED = "下载的视频", "助手的录像", "分析过的视频"
# 说法里不是名字的字：「讲养老院的那个视频」只留「养老院」
_HEAD = re.compile(r"^(?:(?:我的|那个|这个|那条|这条|那部|之前|上次|昨天|今天|刚才|关于|有关|一个|讲|说|叫|名字叫)的?)+")
_TAIL = re.compile(r"(?:的?(?:那个|这个|那条|这条|那部|视频|录像|录屏|影片|片子|文件|那集|一个))+的?$|的$")


@dataclass(frozen=True)
class Known:
    """一个认得的视频。path 视频文件（原片不在了是分析结果的文件夹）；folder 分析结果放的地方。"""
    name: str
    path: Path
    folder: Path
    kind: str
    at: str = ""       # 下载 / 录下的时刻（ISO）
    seconds: float = 0

    @property
    def analysed(self) -> bool:
        return (self.folder / library.BRIEF).is_file()

    @property
    def when(self) -> str:
        return self.at[5:16].replace("T", " ")

    def line(self) -> str:
        """给模型看的一行：名字、哪一种、什么时候的、多长、讲什么、文件在哪。"""
        s = round(self.seconds)
        length = f"{s // 60}:{s % 60:02d}" if s else ""
        what = library.about(self.folder) if self.analysed else "还没分析过，内容不清楚"
        return f"- 「{self.name}」" + " · ".join(x for x in (self.kind, self.when, length, what) if x) + f"\n  path：{self.path}"


@dataclass
class Match:
    """认的结果：one 就是它；several 都像、分不出；why 怎么对上的（一样 / 包含 / 读音一样 / 内容 / 接近）。"""
    one: Known | None = None
    several: list[Known] = field(default_factory=list)
    why: str = ""


def core(words: str) -> str:
    """去掉说法里不是名字的字；去完不剩两个字就用原话。"""
    text = words.strip().strip("'\"「」『』《》“”").replace("…", "")
    got = _TAIL.sub("", _HEAD.sub("", text)).strip()
    return got if len(fuzzy.normalize(got)) >= 2 else text


def known(video_dir: Path) -> list[Known]:
    """视频库里下好的、助手的录像、原片不在了但分析结果还在的，新的在前。"""
    out: list[Known] = []
    for v in library.videos(video_dir):
        info = library.load_json(v.parent, library.INFO) or {}
        out.append(Known(v.stem, v, v.parent, DOWNLOADED, str(info.get("at") or ""), _number(info.get("seconds"))))
    records = Path(video_dir).parent / "recordings"
    for meta in records.rglob("*.json") if records.is_dir() else ():
        video = meta.with_suffix(".mp4")
        if meta.name.endswith(".trace.json") or not video.is_file():
            continue
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            title = str(data.get("title") or "").strip()
        except (OSError, ValueError, AttributeError):
            continue
        out.append(Known(title or video.stem, video, Path(video_dir) / video.stem, RECORDED,
                         str(data.get("started") or ""), _number(data.get("seconds"))))
    have = {k.folder for k in out}
    out += [Known(b.parent.name, b.parent, b.parent, ANALYSED) for b in library.briefs(video_dir) if b.parent not in have]
    return sorted(out, key=lambda k: k.at, reverse=True)


def _number(value) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def match(words: str, among: list[Known]) -> Match:
    """这个说法是哪个视频。"""
    path = Path(words)
    if path.is_absolute() or path.suffix.lower() in library.MEDIA_EXT:  # 抄错了的路径：按文件名认
        words = path.stem if path.suffix else path.name
    whole = fuzzy.normalize(words)
    if not whole:
        return Match()
    same = [k for k in among if whole in (fuzzy.normalize(k.name), fuzzy.normalize(k.path.stem), fuzzy.normalize(k.folder.name))]
    if same:
        return _settled(same, "一样")
    want = core(words)
    scored = [(k, m) for k in among if (m := fuzzy.score(want, k.name)) is not None and m.score >= fuzzy.THRESHOLD]
    for why in ("一样", "包含", "读音一样"):
        if hits := [k for k, m in scored if m.why == why]:
            return _settled(hits, why)
    key = fuzzy.normalize(want)
    if hits := [k for k in among if k.analysed and key in fuzzy.normalize(library.words_of(k.folder))]:
        return _settled(hits, "内容")
    scored.sort(key=lambda x: -x[1].score)
    return _settled([k for k, m in scored if scored[0][1].score - m.score <= CLOSE], "接近")


NAMED_MIN = 3  # 原话和名字至少连着对上这么多个字（按读音），才算提到了名字


def alike(words: str, picked: Known, among: list[Known]) -> list[Known]:
    """用户的原话里提到 picked 名字的那一截，还有哪些视频一样对得上（含它自己）；原话没提名字就只有它。"""
    said = fuzzy.syllables(words)

    def shared(k: Known) -> int:
        return max(_run(said, fuzzy.syllables(k.name)), _run(said, fuzzy.syllables(k.path.stem)))

    best = shared(picked)
    if best < NAMED_MIN:
        return [picked]
    return [picked, *(k for k in among if k.path != picked.path and shared(k) >= best)]


def only_one_mentions(what: str, among: list[Known]) -> Known | None:
    """几个视频里只有一个的内容提到了 what：就是它。"""
    key = fuzzy.normalize(what)
    hits = [k for k in among if k.analysed and key and key in fuzzy.normalize(library.words_of(k.folder))]
    return hits[0] if len(hits) == 1 else None


def _run(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    """两串里最长的一截连着相同的有多长（longest common substring）。"""
    best, row = 0, [0] * (len(b) + 1)
    for x in a:
        new = [0] * (len(b) + 1)
        for j, y in enumerate(b, 1):
            if x == y:
                new[j] = row[j - 1] + 1
                best = max(best, new[j])
        row = new
    return best


def _settled(hits: list[Known], why: str) -> Match:
    if not hits:
        return Match()
    return Match(one=hits[0], why=why) if len(hits) == 1 else Match(several=hits, why=why)


def ask_which(said: str, several: list[Known]) -> str:
    """对上好几个：列给模型，让它问用户。"""
    more = f"（只列了最近的 {LISTED} 个）" if len(several) > LISTED else ""
    return (f"「{said}」对得上 {len(several)} 个视频{more}：\n" + "\n".join(k.line() for k in several[:LISTED]) + "\n"
            "现在就用 ask_user 问是哪一个，最多列三个：title 写视频名，detail 写日期和时长。"
            "不要自己挑一个，程序会退回来；用户挑了哪个，再写它的 path；用户说的本来就是全部，才一个一个来")


def none_like(said: str, among: list[Known]) -> str:
    """一个都不像：列最近的几个。"""
    if not among:
        return f"没有叫「{said}」的视频，视频页里也还没有别的视频。是网上的就问用户要链接"
    return (f"没有像「{said}」的视频。最近的有：\n" + "\n".join(k.line() for k in among[:RECENT]) + "\n"
            "看得出用户说的是其中哪个就用它，回答开头说一句当成了哪个；看不出来就用 ask_user，"
            "把最可能的两三个列成选项（title 写视频名，detail 写日期和时长）")


def taken_as(said: str, k: Known) -> str:
    return f"（用户说的是「{said}」，当成了「{k.name}」：回答时说一句当成了哪个，好让用户发现认错了）"
