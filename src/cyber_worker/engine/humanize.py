"""聊天回答的拟人化后处理（message chunking + casual punctuation + typo injection）。

模型写好的闲聊回答，发出前由程序加工，像真人在聊天软件里打字：
- 拆成几条消息：在句读、逗号、空格处按概率断开，同一段话每次拆法不同；话多 / 活泼拆得碎，话少一两条；
- 标点是固定的习惯（不随机），看话量和勤奋：话少或不勤奋的逗号打空格、句尾不加句号，中间的句尾不加句号，
  话多又勤奋的标点规整；
- 偶尔一个同音错字（勤奋的发前看一眼，不留；越不勤奋留得越多一点）：不影响理解的（在 / 再、的 / 得）就留着；
  会让意思反过来的（买 / 卖）极少放，放了紧跟一条只发对的那个字。

绝不动的：数字、时间、金额、链接、引号书名号括号里的原话、引用行（「> 」开头）。
清单、步骤、带换行的结构、长文原样返回。结果里空一行 = 下一条消息（和 chat.say 的约定一样）。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from cyber_worker.engine.links import find_links

LONG = 160  # 超过这么多字算长文（解释、讲道理、写东西）：不拆不改
MAX_BY_TALK = (2, 2, 3, 3, 4, 4, 5, 5, 6, 6)  # 话量 1–10 → 最多几条
MIN_PIECE = 2  # 一条至少几个字（只发一个字的只有改错字那条）

SENTENCE_END = "。！？!?…～~"
COMMA = "，,；;"
SPACE = " "
# 不影响理解的同音错字：留着不改（他 / 她 会改掉说的是谁，不算）
HARMLESS = {"在": "再", "再": "在", "的": "得", "做": "作"}
# 输入法错是整个词选错，不会把常用词里的一个字换掉：这些词里不放错字
WORDS = ("现在", "正在", "存在", "实在", "所在", "好在", "自在", "在乎", "在意", "在于", "不在", "在线", "再见", "再次",
         "不再", "一再", "再说", "再也", "的确", "目的", "的话", "做法", "做梦", "叫做", "看做", "当做")
# 会让意思不一样的：放了马上补发对的字
MISLEADING = {"买": "卖", "卖": "买"}
HARMLESS_P = 0.06  # 一次回答里放一个不影响理解的错字的概率（活泼档再加减）
MISLEADING_P = 0.015

_LIST = re.compile(r"(?:^|\n|\s)(?:[1-9]\d?[.、)）]|[-*•·]\s|[①-⑳])")
_DIGIT = re.compile(r"[0-9０-９]+(?:[.:：,，][0-9０-９]+)*")
_PAIRS = {"「": "」", "『": "』", "“": "”", "《": "》", "（": "）", "(": ")", "【": "】", "‘": "’", '"': '"'}
_CJK = re.compile(r"[一-鿿]")


@dataclass(frozen=True)
class Voice:
    """个性里管说话的三档，都是 1–10，5 是中间：话量、活泼管拆几条，话量、勤奋管标点和错字。"""

    talk: int = 5
    lively: int = 5
    grit: int = 5


LAZY, PLAIN, NEAT = "lazy", "plain", "neat"


def punctuation(voice: Voice) -> str:
    """标点习惯：话少或不勤奋 → 省事（逗号打空格、不打句号）；话多又勤奋 → 规整；其余 → 只是句尾不加句号。"""
    if voice.talk <= 3 or voice.grit <= 3:
        return LAZY
    if voice.talk >= 7 and voice.grit >= 7:
        return NEAT
    return PLAIN


STICKER_MARK = "[表情包]"  # 回答里放表情包的位置：单独一条，页面打到这里就放图


def place_sticker(text: str, sent: bool) -> str:
    """把回答里的 [表情包] 变成单独一条（只留第一个）；这次没发图就去掉。
    放哪由模型按怎么接最顺来定（开头、中间、结尾都行）；它忘了写才兜底：放在第一句后面，只有一句就放最后。"""
    if STICKER_MARK not in text:
        return _after_first(text) if sent else text
    head, _, tail = text.partition(STICKER_MARK)
    tail = tail.replace(STICKER_MARK, "")
    parts = [p.strip() for p in (head, tail)]
    if not sent:
        return "\n\n".join(p for p in parts if p)
    return "\n\n".join(p for p in (parts[0], STICKER_MARK, parts[1]) if p)


_FIRST_END = re.compile(r"[。！？!?…~～]+")


def _after_first(text: str) -> str:
    paras = [p for p in text.split("\n\n") if p.strip()]
    if len(paras) > 1:
        return "\n\n".join([paras[0], STICKER_MARK, *paras[1:]])
    m = _FIRST_END.search(text)
    rest = text[m.end():].strip() if m else ""
    if m and len(rest) >= 4:
        return "\n\n".join([text[:m.end()].strip(), STICKER_MARK, rest])
    return text


_MD = (
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),           # **加粗**
    (re.compile(r"(?<![\w*])__(.+?)__(?![\w*])"), r"\1"),  # __加粗__
    (re.compile(r"`([^`\n]+)`"), r"\1"),                # `代码`
    (re.compile(r"(?m)^#{1,6}\s+"), ""),                 # 行首的 # 标题号
)


def plain(text: str) -> str:
    """聊天气泡只显示纯文字：去掉模型顺手写的加粗、代码、标题标记，只留里面的字。清单的「1.」「-」照留。"""
    for pattern, keep in _MD:
        text = pattern.sub(keep, text)
    return text


def without_mark(text: str) -> str:
    """发到聊天软件、记日志时：去掉 [表情包] 这一条。"""
    return "\n\n".join(p for p in text.split("\n\n") if p.strip() != STICKER_MARK) if STICKER_MARK in text else text


_QUOTE = re.compile(r"(?m)^(?:>[^\n]*\n)+")  # 一段开头的「> 原话」：引用，跟着它后面那句走


def structured(text: str) -> bool:
    """清单、步骤、带换行的内容、长文：照原样发。开头引用的原话不算。"""
    flat = _QUOTE.sub("", text).replace("\n\n", "")
    return len(flat) > LONG or "\n" in flat or bool(_LIST.search(text))


def _protected(text: str) -> list[bool]:
    """每个字能不能动：数字、链接、成对符号里面（含两头）都不能。"""
    keep = [False] * len(text)

    def mark(a: int, b: int) -> None:
        for i in range(max(0, a), min(len(text), b)):
            keep[i] = True

    for m in _DIGIT.finditer(text):
        mark(m.start() - 1, m.end() + 1)  # 数字两边的字（3点、¥5、5块）也不动
    for a, b, _ in find_links(text):
        mark(a, b)
    i = 0
    while i < len(text):
        close = _PAIRS.get(text[i])
        j = text.find(close, i + 1) if close else -1
        if j > 0:
            mark(i, j + 1)
            i = j + 1
        else:
            i += 1
    for line in re.finditer(r"(?m)^>.*$", text):  # 引用的原话
        mark(line.start(), line.end())
    return keep


def _chars(text: str) -> int:
    return len(re.sub(r"\s", "", text))


def _cuts(part: str, keep: list[bool], voice: Voice, rng: random.Random) -> list[tuple[int, int]]:
    """挑断开的地方：(这条到哪, 下一条从哪)。短句尤其爱拆，活泼、话多的拆得更碎。"""
    lean = (voice.lively - 5) * 0.04 + (voice.talk - 5) * 0.03
    out: list[tuple[int, int]] = []
    start = 0
    for i, ch in enumerate(part):
        if keep[i] or i + 1 >= len(part):
            continue
        if ch in SENTENCE_END:
            j = i + 1
            while j < len(part) and part[j] in SENTENCE_END:  # 「？！」「……」连着的一起
                j += 1
            end, nxt, p = j, j, 0.6 + lean
        elif ch in COMMA:
            end, nxt, p = i, i + 1, 0.22 + lean
        elif ch == SPACE and i and _CJK.match(part[i - 1] or ""):
            end, nxt, p = i, i + 1, 0.3 + lean
        else:
            continue
        while nxt < len(part) and part[nxt] == SPACE:
            nxt += 1
        if out and out[-1][1] > end:  # 已经断在后面了（连着的标点）
            continue
        if _chars(part[start:end]) < MIN_PIECE or _chars(part[nxt:]) < MIN_PIECE:
            continue
        if _chars(part[start:end]) <= 8:
            p += 0.1  # 短的更像随手一发
        if rng.random() < p:
            out.append((end, nxt))
            start = nxt
    return out


def split(text: str, voice: Voice, rng: random.Random) -> list[str]:
    """拆成几条。模型自己空行分开的照分，每段里再随机断；超过这个话量的上限就随机合回去。"""
    pieces: list[str] = []
    for part in text.split("\n\n"):
        keep = _protected(part)
        start = 0
        for end, nxt in _cuts(part, keep, voice, rng):
            pieces.append(part[start:end])
            start = nxt
        pieces.append(part[start:])
    pieces = [p.strip() for p in pieces if p.strip()]
    most = MAX_BY_TALK[max(1, min(10, voice.talk)) - 1]
    while len(pieces) > most:  # 合回去：挑一处，用原来的标点接上（断在逗号处的补一个逗号）
        k = rng.randrange(len(pieces) - 1)
        a, b = pieces[k], pieces[k + 1]
        glue = "" if a[-1] in SENTENCE_END else "，"
        pieces[k:k + 2] = [a + glue + b]
    return pieces


def casual(piece: str, voice: Voice) -> str:
    """按这个人的标点习惯改（同一个人每次都一样）。问号、感叹号照留：它们带语气。"""
    style = punctuation(voice)
    if style == NEAT:
        return piece
    keep = _protected(piece)
    out = list(piece)
    if style == LAZY:  # 省事：两个汉字中间的逗号、句号都打成空格
        for i, ch in enumerate(piece):
            if ch in "，。" and not keep[i] and 0 < i < len(piece) - 1 \
                    and _CJK.match(piece[i - 1]) and _CJK.match(piece[i + 1]):
                out[i] = " "
    text = "".join(out)
    if text.endswith("。") and not keep[-1]:  # 聊天里句尾不加句号
        text = text[:-1]
    return text


def typo(pieces: list[str], voice: Voice, rng: random.Random) -> list[str]:
    """最多放一个同音错字。会误会的那种，紧跟一条只发对的那个字。勤奋的（7 档起）发前看一眼，不留。"""
    if voice.grit >= 7:
        return pieces
    lean = 1 + (5 - voice.grit) * 0.25
    misleading = rng.random() < MISLEADING_P * lean
    if not misleading and rng.random() >= HARMLESS_P * lean:
        return pieces
    table = MISLEADING if misleading else HARMLESS
    spots = [(k, i) for k, p in enumerate(pieces) for i, ch in enumerate(p)
             if ch in table and not _protected(p)[i]
             and 0 < i < len(p) - 1 and _CJK.match(p[i - 1]) and _CJK.match(p[i + 1])
             and p[i - 1:i + 1] not in WORDS and p[i:i + 2] not in WORDS]
    if not spots:
        return pieces
    k, i = rng.choice(spots)
    p = pieces[k]
    out = [*pieces[:k], p[:i] + table[p[i]] + p[i + 1:], *pieces[k + 1:]]
    if misleading:
        out.insert(k + 1, p[i])
    return out


PLAIN = Voice()


def humanize(text: str, voice: Voice = PLAIN, rng: random.Random | None = None) -> str:
    """加工一段闲聊回答，空一行分开每条消息。结构化的内容、长文原样返回。"""
    rng = rng or random.Random()
    text = text.strip()
    if STICKER_MARK in text:  # 表情包前后各自加工，位置不动
        parts = [humanize(p, voice, rng) for p in text.split(STICKER_MARK)]
        return f"\n\n{STICKER_MARK}\n\n".join(parts).strip()
    if not text or structured(text):
        return text
    quotes: list[str] = []

    def hold(m: re.Match) -> str:  # 引用先换成占位符，拆完再放回它后面那句的前面
        quotes.append(m.group(0))
        return f"\x00{len(quotes) - 1}\x00"
    text = "\n\n".join(_QUOTE.sub(hold, part) if part.startswith(">") else part for part in text.split("\n\n"))
    pieces = [casual(p, voice) for p in split(text, voice, rng)]
    pieces = typo([p for p in pieces if p], voice, rng)
    return re.sub("\x00(\\d+)\x00", lambda m: quotes[int(m.group(1))], "\n\n".join(pieces))
