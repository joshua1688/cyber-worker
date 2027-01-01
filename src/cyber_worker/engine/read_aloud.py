"""把一句想法变成适合念的话：去掉表情符号、网址和排版记号，数字写成汉字，太长的只念前面几句。
语气按词和表情猜。"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass

from cyber_worker.engine.ports.tts import Line
from cyber_worker.engine.voice_cast import AFRAID, ANGRY, CALM, DISGUSTED, HAPPY, SAD, SURPRISED, Voice

_MEASURES = "个|屏|条|次|步|页|张|件|位|种|份|秒|遍|行|段|台|只|家|本|句|天|块|分钟|小时"  # 前面的 2 念「两」
LONGEST = 80  # 字：约二十秒，再长下一步早来了
MARKS = re.compile(r"[，。！？!?；;…：:、,]+")
DIGITS = "零一二三四五六七八九"

_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\uFE0F\u200D\u20E3]+")
_FACES = ((SAD, "😭😢😞😔😟😣😩😫🥲😥😓💔🙁☹"), (ANGRY, "😡🤬😠😤👿💢"), (AFRAID, "😱😨😰"), (DISGUSTED, "🙄😒🤮🤢"),
          (SURPRISED, "😮😲🤯😳🙀❗❓"), (HAPPY, "😀😃😄😁😆😂🤣😊🥰😍🥳😎🎉✨👍💪✅❤"))
_LAUGHING = "😂🤣😆"
# 聊天软件用方括号写的表情，和用符号拼的脸：都是神情，不是要念的字
_STICKERS = re.compile(
    r"\[(?:微笑|撇嘴|得意|流泪|害羞|大哭|尴尬|发怒|调皮|呲牙|惊讶|难过|囧|抓狂|偷笑|愉快|白眼|傲慢|惊恐|憨笑|咒骂|疑问|晕|衰"
    r"|擦汗|抠鼻|鼓掌|坏笑|鄙视|委屈|快哭了|阴险|亲亲|可怜|笑脸|脸红|破涕为笑|恐惧|失望|无语|嘿哈|捂脸|奸笑|机智|皱眉"
    r"|耶|吃瓜|天啊|Emm|旺柴|打脸|翻白眼|让我看看|叹气|苦涩|裂开|抱拳|合十|爱心|心碎|笑哭|doge|狗头|流汗)\]")
_KAOMOJI = re.compile(r"[(（][^()（）\u4e00-\u9fffA-Za-z0-9，。、]{2,14}[)）][ﾉノ╯っ]?")
# 先看没成的：「没找到」里也有「找到」
_WORDS = ((SAD, r"没找到|找不到|没做成|没成功|没能|失败|打不开|没反应|还是不行|可惜|遗憾|唉|哎"),
          (SURPRISED, r"咦|哇|诶|居然|竟然|没想到|奇怪|怎么(?:会|又|变|不见|没了)"),
          (HAPPY, r"找到了|搞定|成功了|做好了|做完了|完成了|太好了|终于|好耶|哈哈"))


# 念的时候出的一声 → 模型认的标签
SOUNDS = {"叹气": "[Sigh]", "笑": "[Laughter]"}


@dataclass(frozen=True)
class Piece:
    """同一种语气的一段话。"""
    text: str
    mood: str = CALM
    sound: str = ""   # 开头出的一声（SOUNDS）


def shows_feeling(text: str) -> bool:
    """话里明明白白带着情绪：有感叹号、表情。平常的陈述句不算：每种语气是另一套音色，换来换去像换了个人。"""
    return bool(re.search(r"[!！]", text) or _EMOJI.search(text) or _STICKERS.search(text) or _KAOMOJI.search(text))


def mood_of(text: str) -> str:
    for mood, faces in _FACES:
        if any(c in text for c in faces):
            return mood
    for mood, words in _WORDS:
        if re.search(words, text):
            return mood
    return HAPPY if re.search(r"[!！]\s*$", _EMOJI.sub("", text)) else CALM


def _digits(s: str) -> str:
    return "".join(DIGITS[int(c)] for c in s)


def _under_10000(n: int) -> str:
    out, gap = "", False
    for unit, name in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        d, n = divmod(n, unit)
        if d:
            out += ("零" if gap and out else "") + DIGITS[d] + name
            gap = False
        elif out:
            gap = True
    return out


def number_words(s: str) -> str:
    """阿拉伯数字 → 念法。开头是 0 的、超过八位的（电话、单号）一个个念。"""
    whole, _, part = s.partition(".")
    if len(whole) > 8 or (len(whole) > 1 and whole[0] == "0"):
        return _digits(whole) + ("点" + _digits(part) if part else "")
    high, low = divmod(int(whole), 10000)
    said = _under_10000(low)
    if high:
        said = _under_10000(high) + "万" + ("零" if 0 < low < 1000 else "") + said
    said = said or "零"
    if said.startswith("一十"):
        said = said[1:]
    return said + ("点" + _digits(part) if part else "")


def _clock(m: re.Match) -> str:
    hour, minute = number_words(str(int(m[1]))), int(m[2])
    said = "两点" if hour == "二" else hour + "点"
    return said + (("零" if minute < 10 else "") + number_words(str(minute)) + "分" if minute else "整")


def _numbers(text: str) -> str:
    text = re.sub(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?![\d:：])", _clock, text)
    text = re.sub(r"(?<!\d)(\d{4})(?=\s*年)", lambda m: _digits(m[1]), text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*[%％]", lambda m: "百分之" + number_words(m[1]), text)
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    text = re.sub(r"(?<![\d.A-Za-z])2(?=\s*(?:" + _MEASURES + "))", "两", text)
    text = re.sub(r"(?<=\d)\s*[-–~～]\s*(?=\d)", "到", text)
    return re.sub(r"(?<![A-Za-z\d.])\d+(?:\.\d+)?(?![A-Za-z\d])", lambda m: number_words(m[0]), text)


# 大写缩写（APK、PDF，APKPure 里的 APK）；本来就当一个词念的不拆
_LETTERS = re.compile(r"(?<![A-Za-z])(?!(?:NASA|OPPO|VIVO|IKEA|JAVA|WIFI)(?![A-Za-z]))[A-Z]{2,5}(?=[A-Z][a-z]|(?![A-Za-z]))")


def _spelled(text: str) -> str:
    """缩写的字母隔开写：挨在一起时模型会念漏（「APK」念成「AK」）。"""
    return re.sub(r"(?<=[^\x00-\x7f]) | (?=[^\x00-\x7f])", "", _LETTERS.sub(lambda m: " ".join(m[0]) + " ", text))


# 说的是文字、表格的一行（háng）：「这行字」「第三行」「上行有个错字」。
# 「一行人」「这行吗」「上行速度」「三人行」「换行程」念 xíng，不换
_COUNT = "[一二两三四五六七八九十百几]"
_LINE = re.compile(
    rf"((?:第|这|那|哪|上|下|前|后|每|另|隔|末){_COUNT}+|(?<!一路上)(?:{_COUNT}*[二两三四六七八九十百几]|{_COUNT}+五|一)|[换首末每逐空隔整])行(?![人程驶为不])"
    r"|(五|[这上下])行(?=[字里是有写没空第后前末开结]|的[字内数名])")


def _lines_of_text(text: str) -> str:
    """「行」是多音字，模型常念错：换成同音的「航」。"""
    return _LINE.sub(lambda m: (m[1] or m[2]) + "航", text)


def spoken(text: str) -> str:
    text = _KAOMOJI.sub("🙂", _STICKERS.sub("🙂", text))  # 当成普通表情，下面一起去掉
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(rf"(?<=\w)\s*{_EMOJI.pattern}\s*(?=\w)", "，", text)  # 句子中间的表情：停一下
    text = re.sub(r"[`*#_|<>\[\]{}]+", " ", _EMOJI.sub("", text))
    text = re.sub(r"[「」『』“”\"]", "", _numbers(text))
    text = re.sub(r"\s*\n\s*", "。", text.strip())
    text = re.sub(r"(?<=[^\x00-\x7f])\s+|\s+(?=[^\x00-\x7f])", "", text)
    text = re.sub(r"[。]{2,}", "。", text)
    if len(text) > LONGEST:
        parts, kept = re.findall(r"[^。！？!?；;]+[。！？!?；;]*", text), ""
        for p in parts:
            if kept and len(kept) + len(p) > LONGEST:
                break
            kept += p
        text = kept if len(kept) <= LONGEST else kept[:LONGEST].rsplit("，", 1)[0] + "。"
    if not re.search(r"[\w]", text):
        return ""
    text = _spelled(_lines_of_text(text))
    return text if text[-1] in "。！？!?…" else text + "。"


def laughs(text: str) -> bool:
    return any(c in text for c in _LAUGHING)


def by_words(text: str) -> list[Piece]:
    """整段一种语气，按词和表情猜。"""
    said = spoken(text)
    return [Piece(said, mood_of(text) if shows_feeling(text) else CALM, sound="笑" if laughs(text) else "")] if said else []


def script(pieces: list[Piece], voice: Voice) -> list[Line]:
    """每一段念什么字、用哪个音色。"""
    out = []
    for p in pieces:
        text = SOUNDS.get(p.sound, "") + p.text
        if not voice.moods and p.mood == SAD and not p.sound:
            text = SOUNDS["叹气"] + text  # 只有一种语气的声音：难过时先叹一口气
        out.append(Line(text, voice.preset(p.mood)))
    return out


class Turns:
    """同一步想法只给一个页面念：桌面应用和浏览器可以同时开着直播窗，谁先来要就归谁。"""
    KEEP = 200

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._given: OrderedDict[str, None] = OrderedDict()

    def take(self, step: str) -> bool:
        with self._lock:
            if step in self._given:
                return False
            self._given[step] = None
            if len(self._given) > self.KEEP:
                self._given.popitem(last=False)
            return True

    def reset(self) -> None:
        """播报刚打开：正在做的这一步可以再念一次。"""
        with self._lock:
            self._given.clear()
