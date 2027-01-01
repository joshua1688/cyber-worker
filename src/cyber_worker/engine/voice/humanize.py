"""聊天回答的拟人化后处理（message chunking + casual punctuation + typo injection）。

模型写好的闲聊回答，发出前由程序加工，像真人在聊天软件里打字：
- 拆成几条消息：在句读、逗号、空格处按概率断开，同一段话每次拆法不同；话多 / 活泼拆得碎，话少一两条；
- 标点是固定的习惯（不随机），看话量和勤奋：话少或不勤奋的逗号打空格、句尾不加句号，中间的句尾不加句号，
  话多又勤奋的标点规整；
- 时不时打错一处，像拼音输入法选错同音词（应该 → 因该、联系 → 练习）或单字（在 / 再、买 / 卖）；
  改不改有概率：会误会的多半紧跟一条改过来（「买」「*买」「打错了 买」），不要紧的多半懒得改；
  越勤奋错得越少、改得越多。

绝不动的：数字、时间、金额、链接、引号书名号括号里的原话、引用行（「> 」开头）。
清单、步骤、带换行的结构、长文原样返回。结果里空一行 = 下一条消息（和 chat.say 的约定一样）。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from cyber_worker.engine.links import find_links
from cyber_worker.engine.voice.occasions import CHAT, Occasion

LONG = 160  # 超过这么多字算长文（解释、讲道理、写东西）：不拆不改
MAX_BY_TALK = (2, 2, 3, 3, 4, 4, 5, 5, 6, 6)  # 话量 1–10 → 最多几条
MIN_PIECE = 2  # 一条至少几个字（只发一个字的只有改错字那条）

SENTENCE_END = "。！？!?…～~"
COMMA = "，,；;"
SPACE = " "
# 拼音输入法的错：大多是整个词选成了同音的另一个词，少数是单字（的 / 得、在 / 再）选错。
# 不影响理解的：看的人一眼明白，多半懒得改
HARMLESS = {"在": "再", "再": "在", "的": "得", "地": "的", "得": "的", "做": "作", "像": "象", "吗": "嘛"}
HARMLESS_WORDS = {"应该": "因该", "再见": "在见", "那里": "哪里", "好像": "好象", "既然": "即然", "必须": "必需",
                  "厉害": "利害", "一起": "一齐", "反应": "反映", "截止": "截至", "账号": "帐号", "戴着": "带着",
                  "座位": "坐位", "做饭": "作饭", "做事": "作事", "已经": "已近", "知道": "知到", "这么": "这摸",
                  "怎么": "怎摸", "时候": "时侯", "一下": "一吓", "其实": "其时"}
# 输入法错是整个词选错，不会把常用词里的一个字换掉：这些词里不放单字的错
WORDS = ("现在", "正在", "存在", "实在", "所在", "好在", "自在", "在乎", "在意", "在于", "不在", "在线", "再见", "再次",
         "不再", "一再", "再说", "再也", "的确", "目的", "的话", "做法", "做梦", "叫做", "看做", "当做",
         "地方", "地址", "地铁", "地图", "土地", "地点", "得到", "觉得", "记得", "值得", "懂得", "获得", "得了", "舍得",
         "好像", "图像", "想像", "像素", "偶像", "干嘛", "其他", "吗啡")
# 词表里的词是更长的词的一部分时不换（「到时候」里的「时候」、「有事情」里的「有事」）
LONGER = ("到时候", "有事情", "时间段", "事情况", "其中间")
# 会让人误会的：多半紧跟一条改过来的
MISLEADING = {"买": "卖", "卖": "买", "他": "她", "她": "他"}
MISLEADING_WORDS = {"联系": "练习", "出发": "处罚", "时间": "事件", "会议": "回忆", "其中": "期中", "地址": "地质",
                    "有事": "有时", "结束": "借书", "回去": "会去", "回来": "会来", "公式": "公事",
                    "发型": "发行", "事情": "实情", "收到": "受到", "订票": "定票"}
TYPO_P = 0.2       # 一次回答里打错一处的概率（中间的勤奋档；越不勤奋越高，越勤奋越低）
TYPO_MAX = 80       # 比这长的是在讲一件事（真假、做法、道理），不是随口聊：不打错字
FIX_HARMLESS = 0.15     # 不影响理解的错：改过来的概率（中间档；越勤奋越爱改）
FIX_MISLEADING = 0.85   # 会误会的错：改过来的概率（偶尔没注意 / 懒得改）
# 补发的那条怎么写：只发对的、前后加星号、「是…」、说一句打错了
FIXES = (("{}", 5), ("*{}", 3), ("{}*", 1), ("是{}", 1), ("打错了 {}", 1))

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
    (re.compile(r"(?m)^\s*```.*\n?"), ""),               # 代码块的围栏
    (re.compile(r"(?mi)^>\s*\[!(?:WARNING|IMPORTANT|注意|警告|重要)\]\s*"), "注意："),  # 提示框
    (re.compile(r"(?mi)^>\s*\[!(?:CAUTION|小心)\]\s*"), "小心："),
    (re.compile(r"(?mi)^>\s*\[!(?:TIP|提示|小贴士)\]\s*"), "小贴士："),
    (re.compile(r"(?mi)^>\s*\[!(?:NOTE|说明)\]\s*"), "说明："),
)


def plain(text: str) -> str:
    """纯文字（聊天气泡、发到聊天软件的通知）：去掉加粗、代码、标题、提示框这些排版标记，只留里面的字。清单的「1.」「-」照留。"""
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


# 断在这里前一条就只剩个起头：序数、引出下文的词、冒号
_LEAD_IN = re.compile(r"(?:第[一二三四五六七八九十\d]+[步个条点]?|[一二三四五]是|首先|其次|然后|另外|最后|比如|例如|譬如|"
                      r"因为|所以|但是|不过|而且|如果|要是|[：:])\s*$")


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
        elif ch == SPACE and i and _CJK.match(part[i - 1]) and _CJK.match(part[i:].lstrip(SPACE)[:1]):
            # 两边都是汉字的空格才是停顿：「青山 X」「下载 PDF」里的只是中英文之间的排版
            end, nxt, p = i, i + 1, 0.3 + lean
        else:
            continue
        while nxt < len(part) and part[nxt] == SPACE:
            nxt += 1
        if out and out[-1][1] > end:  # 已经断在后面了（连着的标点）
            continue
        if _chars(part[start:end]) < MIN_PIECE or _chars(part[nxt:]) < MIN_PIECE:
            continue
        if _LEAD_IN.search(part[start:end]):  # 只起了个头（「第一」「比如」）：话还没说出来，不断在这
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


def _spots(pieces: list[str]) -> list[tuple[int, int, str, str, bool]]:
    """能打错的地方：（第几条, 从第几个字, 原来的, 打成的, 会不会误会）。"""
    out = []
    for k, p in enumerate(pieces):
        keep = _protected(p)
        for table, bad in ((HARMLESS_WORDS, False), (MISLEADING_WORDS, True)):
            for word, wrong in table.items():
                for m in re.finditer(re.escape(word), p):
                    if not any(keep[m.start():m.end()]) and not any(
                            word in w and p.find(w, max(0, m.start() - len(w))) in range(m.start() - len(w) + 1, m.start() + 1)
                            for w in LONGER):
                        out += [(k, m.start(), word, wrong, bad)] * 2  # 整个词选错最常见
        for i, ch in enumerate(p):
            chars = MISLEADING if ch in MISLEADING else HARMLESS if ch in HARMLESS else None
            if chars is None or keep[i] or not (0 < i < len(p) - 1 and _CJK.match(p[i - 1]) and _CJK.match(p[i + 1])):
                continue
            if any(w in p[max(0, i - 1):i + 2] for w in WORDS if ch in w) or any(
                    p[j:j + len(w)] in HARMLESS_WORDS or p[j:j + len(w)] in MISLEADING_WORDS
                    for w in (*HARMLESS_WORDS, *MISLEADING_WORDS) for j in range(max(0, i - len(w) + 1), i + 1)):
                continue
            out.append((k, i, ch, chars[ch], chars is MISLEADING))
    return out


def typo(pieces: list[str], voice: Voice, rng: random.Random) -> list[str]:
    """最多打错一处（像拼音输入法选错同音词）。改不改看错得要不要紧和这个人勤不勤奋：
    会误会的多半补一条改过来，不要紧的多半懒得改；越勤奋错得越少、改得越多。"""
    care = (voice.grit - 5) / 5  # -0.8 … 1.0
    if rng.random() >= TYPO_P * (1 - 0.75 * care if care > 0 else 1 - 1.5 * care):
        return pieces
    spots = _spots(pieces)
    if not spots:
        return pieces
    k, i, right, wrong, bad = rng.choice(spots)
    p = pieces[k]
    out = [*pieces[:k], p[:i] + wrong + p[i + len(right):], *pieces[k + 1:]]
    fix = (FIX_MISLEADING + 0.1 * care) if bad else (FIX_HARMLESS + 0.35 * max(care, 0) - 0.1 * max(-care, 0))
    if rng.random() < fix:
        form = rng.choices([f for f, _ in FIXES], weights=[w for _, w in FIXES])[0]
        out.insert(k + 1, form.format(right))
    return out


DEFAULT_VOICE = Voice()


def humanize(text: str, voice: Voice = DEFAULT_VOICE, rng: random.Random | None = None, typos: bool = True,
             occasion: Occasion = CHAT) -> str:
    """加工一段闲聊回答，空一行分开每条消息。结构化的内容、长文原样返回。"""
    rng = rng or random.Random()
    text = text.strip()
    if STICKER_MARK in text:  # 表情包前后各自加工，位置不动
        parts = [humanize(p, voice, rng, typos, occasion) for p in text.split(STICKER_MARK)]
        return f"\n\n{STICKER_MARK}\n\n".join(parts).strip()
    if not text or structured(text):
        return text
    quotes: list[str] = []

    def hold(m: re.Match) -> str:  # 引用先换成占位符，拆完再放回它后面那句的前面
        quotes.append(m.group(0))
        return f"\x00{len(quotes) - 1}\x00"
    text = "\n\n".join(_QUOTE.sub(hold, part) if part.startswith(">") else part for part in text.split("\n\n"))
    pieces = [casual(p, voice) for p in (split(text, voice, rng) if occasion.split else [text])]
    pieces = [p for p in pieces if p]
    if typos and occasion.typos and len(text) <= TYPO_MAX:
        pieces = typo(pieces, voice, rng)
    return re.sub("\x00(\\d+)\x00", lambda m: quotes[int(m.group(1))], "\n\n".join(pieces))
