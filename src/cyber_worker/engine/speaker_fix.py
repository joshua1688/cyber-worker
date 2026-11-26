"""按台词核对说话人（text-based speaker attribution correction）和认名字（speaker naming）：音色聚类分好以后，
把一句句台词连同「声音N」给模型看，只让它改那些音色拿不准的句子（一问一答、称呼、接话这些从意思上看得出换了人），
同时给每个声音起叫法（speaker naming）：台词里有名字用名字，没有就是「性别 + 身份」的代称（女水电工、男住户），
性别参考程序量的音高（voice_pitch）；模型没给的按音高写「男」「女」，再听不出才是「说话人N」，再指出哪个声音其实是背景歌曲的歌词。
歌词要两边都对上才算：模型说是歌词，而且那个声音的句子大多是在背景音乐上、或者用别的语种识别出来的。
一批里模型要改的太多（超过拿不准的 CHANGE_MAX），多半是它没看懂：这批的改动不用，名字和歌词照用。

模型只能改拿不准的、只能改成已有的声音；回答对不上规矩的那几条直接丢掉，不重问。
"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMTooLong, LLMUnavailable, Message

PROMPT = Path(__file__).parent / "prompts" / "speaker_fix.md"
CHUNK = 80      # 一次给模型看多少句（不深想时一次最多等 WAIT 秒，回答太长写不完）
WAIT = 90       # 一批最多等多少秒
CONTEXT = 6     # 每批前面多带几句上文（只看不改）
LINE_MAX = 120  # 一句最多给这么多字
UNSURE = "拿不准"
NAME_MAX = 12   # 名字、代称最长几个字（再长多半是一句话，不是名字）
LOW_VOICE, HIGH_VOICE = 150.0, 175.0  # 一个声音音高的中位数（Hz）低于这个多半是男声、高于这个多半是女声；中间拿不准
LYRIC_MUSIC = 0.5  # 一个声音至少这么多句是在背景音乐上识别的……
LYRIC_FOREIGN = 0.6  # ……或者这么多句不是全片的主要语种，模型说它是歌词才信
CHANGE_MAX = 0.3   # 一批里改的超过拿不准句子的这么多：这批改动不用
CHANGE_FLOOR = 2   # 拿不准的句子很少时，改这么几句总是可以的



def lines_of(said: list[dict], at: int, end: int) -> str:
    """行号（从 1 数，全片统一）　声音N　（拿不准）台词。"""
    out = []
    for i in range(max(0, at - CONTEXT), end):
        x = said[i]
        flag = f"（{UNSURE}）" if not x.get("sure", True) and i >= at else ""
        out.append(f"{i + 1}　声音{x.get('speaker')}{flag}　{str(x.get('text') or '')[:LINE_MAX]}")
    return "\n".join(out)


def music_voices(said: list[dict]) -> set[int]:
    """可能是歌的声音（歌词的必要条件）：句子大多在背景音乐上识别出来，或者大多不是全片的主要语种。"""
    langs = [x.get("lang") for x in said if x.get("lang")]
    main = max(set(langs), key=langs.count) if langs else ""
    out = set()
    for v in {x.get("speaker") for x in said if x.get("speaker")}:
        mine = [x for x in said if x.get("speaker") == v]
        music = sum(x.get("event") == "背景音乐" for x in mine) >= LYRIC_MUSIC * len(mine)
        foreign = bool(main) and sum(bool(x.get("lang")) and x.get("lang") != main for x in mine) >= LYRIC_FOREIGN * len(mine)
        if music or foreign:
            out.add(v)
    return out


def voice_pitch(said: list[dict]) -> dict[int, float]:
    """每个声音的音高（各句音高的中位数，没量的句子不算）。"""
    out = {}
    for v in {x.get("speaker") for x in said if x.get("speaker")}:
        tones = sorted(float(x["pitch"]) for x in said if x.get("speaker") == v and x.get("pitch"))
        if tones:
            out[v] = tones[len(tones) // 2]
    return out


def sex_of(pitch: float) -> str:
    """音高多半是男声还是女声；拿不准给空。"""
    return "男" if 0 < pitch < LOW_VOICE else "女" if pitch > HIGH_VOICE else ""


def voice_hints(voices: set, pitch: dict[int, float]) -> str:
    """给模型的提示：每个声音的音高听着多半是男声还是女声。"""
    heard = {"男": "音高偏低，多半是男声", "女": "音高偏高，多半是女声（也可能是小孩）", "": "音高中间，听不出男女"}
    rows = [f"声音{v}：{heard[sex_of(pitch[v])]}" for v in sorted(voices) if v in pitch]
    return ("声音听着（程序量的音高，参考用，台词里的称呼更准）：\n" + "\n".join(rows) + "\n\n") if rows else ""


LOOK_SHOTS = 2   # 每个声音最多看几张它说话时的镜头
LOOK_WAIT = 60   # 看一个声音的画面最多等多少秒
LOOK_RULE = (
    "这几张是一段视频里同一个声音在说话时的画面。只看画面，给这个说话的人写一个看得到的特征，用来和别人区分开："
    "性别、大概年纪、穿着、发型、在做什么，挑最显眼的一两样，短（不超过 8 个字，如「穿工装的女师傅」「戴眼镜的男生」）。"
    "每张画面里都只有同一个人才写；有好几个人、没有人、几张不是同一个人、看不清，就写空。"
    '只回 JSON：{"look": "特征或空"}')


def looks(llm: LLM, said: list[dict], shots: list[dict], want: set[int], root: Path = Path(".")) -> dict[int, str]:
    """要区分的声音（没名字的、和别人重名的）：挑它说得最长的几句，找当时的镜头给模型看，写一句看得到的特征。
    画面里不止一个人、看不出来的不写。shots：{start, end, image}；image 相对 root。"""
    out: dict[int, str] = {}
    for v in sorted(want):
        mine = sorted((x for x in said if x.get("speaker") == v), key=lambda x: x["start"] - x["end"])
        images: list[str] = []
        for x in mine:
            mid = (x["start"] + x["end"]) / 2
            shot = next((s for s in shots if s.get("start", 0) <= mid < s.get("end", 0) and s.get("image")), None)
            if shot is not None and shot["image"] not in images:
                images.append(shot["image"])
            if len(images) >= LOOK_SHOTS:
                break
        pics = tuple(p.read_bytes() for p in (root / i for i in images) if p.is_file())
        if not pics:
            continue
        try:
            raw = ask_json(llm, [Message("system", LOOK_RULE), Message("user", f"声音{v}说话时的画面：", images=pics)],
                           temperature=0.2, think=False, max_seconds=LOOK_WAIT)
        except (LLMTooLong, LLMUnavailable):
            continue
        look = " ".join(str((raw or {}).get("look") or "").split()).strip("「」\"'。 ")
        if 0 < len(look) <= NAME_MAX:
            out[v] = look
    return out


def to_look_at(names: dict[str, str], said: list[dict], lyrics: set[int]) -> set[int]:
    """要看画面的声音：还没有名字的、和别的声音起了一样叫法的（歌词不看）。"""
    voices = {x.get("speaker") for x in said if x.get("speaker")} - set(lyrics)
    taken = [names[str(v)] for v in voices if str(v) in names]
    return {v for v in voices if str(v) not in names or taken.count(names[str(v)]) > 1}


def aliases(names: dict[str, str], voices: set, pitch: dict[int, float], lyrics: set[int],
            seen: dict[int, str] | None = None) -> dict[str, str]:
    """每个声音最后的叫法：模型给的名字 / 身份代称；没有的用画面上看到的特征，再没有按音高写「男」「女」
    （都没有就不写，页面上是「说话人N」）。重名的：每个都有不同的画面特征就补在后面，否则就用同一个叫法，不加编号。"""
    seen = seen or {}
    out = dict(names)
    for v in sorted(voices):
        if str(v) in out or v in lyrics:
            continue
        if seen.get(v):
            out[str(v)] = seen[v]
        elif sex := sex_of(pitch.get(v, 0.0)):
            out[str(v)] = sex
    by: dict[str, list[str]] = {}
    for key in sorted(out, key=int):
        by.setdefault(out[key], []).append(key)
    for name, keys in by.items():
        if len(keys) < 2:
            continue
        marks = [seen.get(int(k), "") for k in keys]
        if all(marks) and len(set(marks)) == len(marks):
            for key, mark in zip(keys, marks, strict=True):
                out[key] = f"{name}（{mark}）"
    return out


def finish(llm: LLM | None, said: list[dict], names: dict[str, str], lyrics: set[int], shots: list[dict],
           root: Path = Path(".")) -> dict[str, str]:
    """定下每个声音的叫法：要区分的先看画面（有模型、有镜头时），再按 aliases 补齐、去重。"""
    voices = {x.get("speaker") for x in said if x.get("speaker")}
    seen = looks(llm, said, shots, to_look_at(names, said, lyrics), root) if llm is not None and shots else {}
    return aliases(names, voices, voice_pitch(said), lyrics, seen)


def fix(llm: LLM, said: list[dict]) -> tuple[dict[int, int], dict[str, str], set[int]]:
    """said：有字的一句句话（按时间，带 speaker / sure / event）。返回（{第几句（从 0 数）: 改成的声音},
    {"声音编号": 名字}, 是歌词的声音）；只有一个声音、问不到给空。"""
    voices = {x.get("speaker") for x in said if x.get("speaker")}
    lyrics: set[int] = set()
    if len(voices) < 2:
        return {}, {}, lyrics
    musical = music_voices(said)
    rules = PROMPT.read_text(encoding="utf-8")
    pitch = voice_pitch(said)
    heard = f"出现过的声音：{'、'.join(f'声音{v}' for v in sorted(voices))}\n\n" + voice_hints(voices, pitch)
    spans = [(at, min(len(said), at + CHUNK)) for at in range(0, len(said), CHUNK)]

    def ask(span: tuple[int, int]):
        try:  # 不深想：深想一批就超时（实测 120 句想了 150 秒还没完）
            return ask_json(llm, [Message("system", rules), Message("user", heard + lines_of(said, *span))],
                            temperature=0.2, think=False, max_seconds=WAIT)
        except LLMTooLong:  # 这一批没答完：当没结果
            return None

    out: dict[int, int] = {}
    names: dict[str, str] = {}
    for at, end in spans:  # 一批一批问：本地模型服务同时发也是排队处理，并发不快
        try:
            raw = ask((at, end))
        except LLMUnavailable:
            return out, names, lyrics
        for v in (raw.get("lyrics") if isinstance(raw, dict) and isinstance(raw.get("lyrics"), list) else []):
            key = str(v).removeprefix("声音").strip()
            if key.isdigit() and int(key) in musical:
                lyrics.add(int(key))
        said_names = raw.get("names") if isinstance(raw, dict) else None
        for who, name in said_names.items() if isinstance(said_names, dict) else []:
            name = str(name or "").strip()
            key = str(who).removeprefix("声音").strip()
            if key.isdigit() and int(key) in voices and 0 < len(name) <= NAME_MAX and key not in names:
                names[key] = name
        mine: dict[int, int] = {}
        for item in (raw or {}).get("fix") or [] if isinstance(raw, dict) else []:
            try:
                i, to = int(item.get("n")) - 1, int(item.get("to"))
            except (AttributeError, TypeError, ValueError):
                continue
            if at <= i < end and not said[i].get("sure", True) and to in voices and to != said[i].get("speaker"):
                mine[i] = to
        unsure = sum(not said[i].get("sure", True) for i in range(at, end))
        if len(mine) <= max(CHANGE_FLOOR, CHANGE_MAX * unsure):
            out.update(mine)
    for v in lyrics:  # 歌词没有名字
        names.pop(str(v), None)
    return out, names, lyrics
