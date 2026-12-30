"""连着聊天（chat_along）时的一问：看聊天画面上的字，对方说了新的没有、下一句回什么、要不要停。

一次小请求，不走规划：规划一步要读几千字、想十来秒，一来一回得好几步，对方等不及。
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.planner.prompt import as_data
from cyber_worker.engine.planner.tools import CHAT_STYLES
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.tone.generator import Persona
from cyber_worker.engine.tone.generator import problem as draft_problem

PROMPT = Path(__file__).parent / "prompts" / "chat_along.md"
LOG_KEPT = 80   # 前面的来回最多带这么多句
RECENT = 8      # 最近这么多句在画面上的照给，更早的只看记录
FRESH_MAX = 30  # 新出现的字最多给几条
TOPIC_EVERY = 5  # 自己每说这么多句，提醒一次别一直围着同一件事
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF][\uFE0F\u200D\U0001F3FB-\U0001F3FF]*")
ECHO = re.compile(r"^[^，。！？?!,]{1,8}[？?]\s*(\S.{3,})$", re.S)  # 「体检？它……」：先反问对方的一个词
OPENER = re.compile(r"^([^，。！？,!?\s]{1,3})[，,！!\s]+(\S.*)$", re.S)  # 「操，你……」：开口先甩一个短词
SAME = 0.85     # 和自己发过的像到这么多算重复
SAME_FROM = 5   # 短的（「哈哈」「确实」）重复很正常，不算

# 吐槽对战每句给几个还没用过的脏字，不总是同一个
SWEARS = ("操你妈", "他妈的", "傻逼", "狗日的", "TM", "臭不要脸", "你妈的", "操", "妈的", "放屁", "王八蛋", "扯犊子",
          "孙子", "蠢货", "滚犊子", "瘪犊子", "狗屁", "龟儿子", "装逼", "屌毛", "老子", "混账东西")
SWEARS_SHOWN = 4
# 吐槽对战的骂法：每句派一种，轮着来，句式跟着骂法变（一次给几种，模型总挑最省事的那种）
WAYS = (
    "拆词：抠出对方话里的动词接上粗口甩回去，后半句说他凭什么",
    "打比方：说他像什么场面、什么东西，用「跟……似的」「活像……」，陈述句",
    "假夸：前半句正经夸他，用「可惜」「就是」拐弯，后半句翻脸",
    "编下场：说他照这样下去会怎样，越离谱越好笑，用「迟早」「哪天」起头",
    "学舌：怪腔怪调重复他刚说的几个字，再补一刀",
    "使唤：命令他去干一件丢人又具体的事，祈使句",
    "戳穿：直接点破他这句话的小心思或者前后矛盾，用「少来」「别装」这类口气",
    "反问：整句只有一个问句，问得他接不上",
    "假装关心：替他着想的口气，越听越气人",
    "定性：不带「你」字，用一句短话给他盖棺定论",
)
# 狠劲和长短也换着来：一直扯着嗓子骂就不狠了
HEATS = ("暴怒，又快又冲，二十来个字", "冷冷地瞧不起，十个字以内", "笑嘻嘻地损，三十来个字",
         "懒得理他，随口一句，十来个字", "下死口，目前最狠的一句，二十来个字", "阴阳怪气，慢条斯理，二十来个字",
         "不耐烦，短促，十五个字左右")
CLEAN_HEATS = ("快人快语，二十来个字", "冷冷地一句，十个字以内", "笑嘻嘻地损，三十来个字", "懒洋洋地随口一句，十来个字",
               "一本正经地胡说，二十来个字", "阴阳怪气，慢条斯理，二十来个字")
# 调侃互损里不许出现的脏字（「操作」「操心」这种不算）
DIRTY = re.compile(r"(?<![体早做曹])操(?![作心场办持控劳纵盘练守行])|[他你她它][妈娘]的|你妈(?!妈)|妈的"
                   r"|傻[逼比叉]|[装牛]逼|煞笔|\bTM\b|\bSB\b|狗日|放屁|狗屁"
                   r"|王八蛋|犊子|龟儿子|屌|臭不要脸|混账|婊", re.I)
FIGHTS = ("roast", "banter")
SCENE_NOTE = ("这是在演戏，开场已经讲好：「{scene}」\n"
              "对方接了就入戏：每句都是你那个角色会说的话，顺着场面往下演，不跳出来解说，也不再讲一遍规则。"
              "对方没接（反问规则、说自己演不了、只夸主意好）：这一句轻轻把它拉进戏里，比如直接演出第一句等它接。"
              "它演着演着出戏了，也用角色的话把它带回来。")
PLACES = ("接在动词后面", "放在开头当语气", "插在句子中间当形容词", "放在最后收尾")  # 脏字放哪
STOCK = re.compile(r"你[^，。！？,!?]{0,10}(?:是|被|让|跟)[^，。！？,!?]{1,14}(?:吧|吗|了|？|\?)")  # 「你脑子是浆糊做的吧」
STOCK_BACK = 5
WORN_BACK = 12   # 最近这么多句里重复出现的说法不再用
WORN_MAX = 12


@dataclass(frozen=True)
class Line:
    """画面上的一项：编号、在窗口左边 / 中间 / 右边、字。"""
    ref: str
    side: str
    text: str


@dataclass(frozen=True)
class Move:
    theirs: str = ""
    text: str = ""
    stop: str = ""
    input: str = ""
    ask: str = ""    # 要用户拿主意的事
    mine: str = ""   # 用户自己在聊天里新说的


def squeeze(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def rules(style: str = "") -> str:
    """这次用的规矩：通用的，加上这种对话风格的。"""
    base = PROMPT.read_text(encoding="utf-8")
    if style not in CHAT_STYLES:
        return base
    return base + "\n\n" + PROMPT.with_name(f"chat_style_{style}.md").read_text(encoding="utf-8")


def recent(lines: Sequence[Line], log: Sequence[tuple[str, str]]) -> list[Line]:
    """画面上早就聊过、记在 log 里的那些不再给一遍：网页聊天整段都在画面上，越聊越长、越想越慢。"""
    older = [squeeze(text) for _, text in log[:-RECENT]]
    latest = [squeeze(text) for _, text in log[-RECENT:]]

    def said(x: Line) -> bool:
        text = squeeze(re.sub(r"^输入框(?:（[^）]*）)?[：:]", "", x.text))
        return len(text) >= 4 and any(text in t for t in older) and not any(text in t for t in latest)
    return [x for x in lines if not said(x)]


def vary(text: str, log: Sequence[tuple[str, str]]) -> str:
    """连着几句一个样（每句都带同一个表情、都先反问一遍对方的词）很像机器：程序去掉重复的那部分，话不改。"""
    mine = [t for who, t in log if who == "我"][-3:]
    used = {c for t in mine for c in EMOJI.findall(t)}
    if (len(mine) >= 2 and all(EMOJI.search(t) for t in mine[-2:])) or used & set(EMOJI.findall(text)):
        text = EMOJI.sub("", text).strip() or text
    if any(ECHO.match(t) for t in mine[-2:]) and (m := ECHO.match(text)):
        text = m.group(1)
    if (m := OPENER.match(text)) and len(m[2]) >= 4 and any((x := OPENER.match(t)) and x[1] == m[1] for t in mine):
        text = m[2]
    return text


def worn(mine: Sequence[str]) -> list[str]:
    """自己最近几句里出现过两次以上的说法（两到四个字，取最长的）：骂来骂去就那几个比喻，听着没劲。"""
    seen: dict[str, int] = {}
    for text in mine[-WORN_BACK:]:
        runs = re.findall(r"[\u4e00-\u9fff]+", text)
        for chunk in {r[i:i + n] for r in runs for n in (2, 3, 4) for i in range(len(r) - n + 1)}:
            seen[chunk] = seen.get(chunk, 0) + 1
    often = [c for c, n in seen.items() if n >= 2 and not set(c) & set("你我他她它的了是不在就还这那")]
    return [c for c in often if not any(c != d and c in d for d in often)][:WORN_MAX]


def ammo(mine: Sequence[str]) -> str:
    """吐槽对战这一句的脏字和要避开的说法。"""
    last = {w: max((i for i, t in enumerate(mine) if w in t), default=-1) for w in SWEARS}
    fresh = sorted(SWEARS, key=lambda w: last[w])  # 没用过的在前，用过的按多久没用排
    start = len(mine) * SWEARS_SHOWN % len(SWEARS) if mine and last[fresh[-1]] < 0 else 0
    pick = [*fresh[start:], *fresh[:start]][:SWEARS_SHOWN]
    n = len(mine)
    out = (f"这一句就用这种骂法——{WAYS[n % len(WAYS)]}。狠劲：{HEATS[n % len(HEATS)]}。脏字{PLACES[n % len(PLACES)]}。"
           "要骂在他刚说的这件事上，换到别处就不成立才算贴；读起来是一句顺嘴的人话。")
    out += f"这一句里要有真脏字，揉进话里、别硬塞，比如：{'、'.join(pick)}（也可以用别的）。"
    if used := [w for w in SWEARS if any(w in t for t in mine[-3:])]:
        out += f"前三句刚用过、这句换别的：{'、'.join(used)}。"
    if mine:
        out += "开头换个样，别又先甩一个脏字再加逗号。"
    if sum("？" in t or "?" in t for t in mine[-2:]) == 2:
        out += "前两句都是反问，这句不许反问、不写问号：换成直接下结论、打个比方、假装夸他再拐弯、给他安个下场，挑一种。"
    if tired := worn(mine):
        out += f"这些你说过好几次了，这句别再用：{'、'.join(tired)}。"
    return out


def wit(mine: Sequence[str]) -> str:
    """调侃互损这一句的损法和要避开的说法。"""
    n, ways = len(mine), WAYS[1:]  # 第一种是接粗口的，不用
    out = f"这一句就用这种损法——{ways[n % len(ways)]}。口气：{CLEAN_HEATS[n % len(CLEAN_HEATS)]}。"
    out += "不带一个脏字，要损在他刚说的这件事上。"
    if tired := worn(mine):
        out += f"这些你说过好几次了，这句别再用：{'、'.join(tired)}。"
    return out


def stock(text: str, mine: Sequence[str]) -> str:
    """又套了前几句刚用过的句式：返回那一截。"""
    m = STOCK.search(text)
    return m[0] if m and any(STOCK.search(t) for t in mine[-STOCK_BACK:]) else ""


def describe(p: Persona, how: str, lines: Sequence[Line], log: Sequence[tuple[str, str]], *, closing: str = "",
             own: Sequence[str] = (), silent: bool = False, fresh: Sequence[str] = (), style: str = "", scene: str = "") -> str:
    out = [f"语言风格：{p.style or '没有特别要求'}（不超过 {p.max_chars} 字）", f"感兴趣：{p.interests or '没写'}",
           f"边界：{p.boundaries or '没写'}", f"怎么聊（用户交代的）：{how}"]
    if scene:
        out.append(SCENE_NOTE.format(scene=scene))
    if log:
        out.append("前面聊的：\n" + "\n".join(f"{who}：{text}" for who, text in log[-LOG_KEPT:]))
        if older := [text for who, text in log[:-LOG_KEPT] if who == "我"]:
            out.append("更早发过的（别再说一样的）：" + " / ".join(older))
    out.append("现在的聊天画面（从上到下）：\n"
               + as_data("\n".join(f"[{x.ref}] {x.side} | {x.text}" for x in recent(lines, log))))
    if fresh:
        out.append("你上一句发出去以后，画面上新出现的字（对方回的多半在这里，可能混着广告、提示）：\n"
                   + as_data("\n".join(fresh[:FRESH_MAX])))
    mine = sum(who == "我" for who, _ in log)
    if mine and mine % TOPIC_EVERY == 0 and not closing and style not in FIGHTS:
        out.append("已经来回好几句了：要是还围着同一件事打转，这句接一下就自然带到别的事上。")
    if style == "roast":
        out.append(ammo([text for who, text in log if who == "我"]))
    if style == "banter":
        out.append(wit([text for who, text in log if who == "我"]))
    if own:
        out.append("右边新冒出来、不是你发的：" + " / ".join(own))
    if silent and style == "roast":
        out.append("等了一会儿，没人说话。聊天里还一句话都没有就由你先开骂；最后一句是自己这边说的，就接着等。")
    elif silent:
        out.append("等了一会儿，没人说话。聊天里还一句话都没有（刚打开、聊天机器人在等你开口）就由你先打个招呼；"
                   "已经聊过、最后一句是自己这边说的，就接着等。")
    if closing and style == "roast":
        out.append("快吵完了：这是最后一句。放一句最狠的收场，不道别、不和解；写在 text 里，不要写 stop。")
    elif closing and style == "banter":
        out.append("快斗完了：这是最后一句。放一句最巧的收场，损得漂亮又不伤和气；写在 text 里，不要写 stop。")
    elif closing:
        out.append("快聊完了：这是最后一句。接住对方刚说的，自然收个尾、道个别，不再问问题；写在 text 里，不要写 stop。"
                   + ("时间到了，对方没说新的也写这一句。" if closing == "time" else ""))
    return "\n\n".join([*out, "只回 JSON。"])


def problem(raw: dict, p: Persona, lines: Sequence[Line], log: Sequence[tuple[str, str]],
            may_lead: bool = False) -> str:
    """may_lead：对方没说新的也可以说（开头、收尾）。这个回答有什么不能用的；没问题是空的。"""
    text = str(raw.get("text") or "").strip()
    if not text or any(str(raw.get(k) or "").strip() for k in ("stop", "ask", "mine")):
        return ""
    theirs = squeeze(str(raw.get("theirs") or ""))
    mine = [t for who, t in log if who == "我"]
    if len(theirs) >= SAME_FROM and any(SequenceMatcher(None, theirs, squeeze(t)).ratio() >= SAME for t in mine):
        return "theirs 写的是你自己发过的话，不是对方说的：重新看对方说了什么，没说新的 text 就留空"
    if log and not may_lead and not str(raw.get("theirs") or "").strip():
        return "theirs 要写上对方这次新说的话；对方没说新的，text 就留空，等他说"
    if why := draft_problem({"reply": True, "text": text}, p):
        return why
    if len(text) >= SAME_FROM and any(SequenceMatcher(None, text, said).ratio() >= SAME for said in mine):
        return "这句和前面发过的几乎一样，换个说法、说点新的"
    if raw.get("input") and raw["input"] not in {x.ref for x in lines}:
        return "input 要写画面上有的编号，看不出就留空"
    return ""


def think(llm: LLM, p: Persona, how: str, lines: Sequence[Line], log: Sequence[tuple[str, str]], *,
          closing: str = "", own: Sequence[str] = (), silent: bool = False,
          fresh: Sequence[str] = (), style: str = "", scene: str = "", retries: int = 1) -> Move | None:
    """None = 没有结论（读不懂、改了还不合规矩）：什么都不发。"""
    messages = [Message("system", rules(style)),
                Message("user", describe(p, how, lines, log, closing=closing, own=own, silent=silent, fresh=fresh,
                                         style=style, scene=scene))]
    for attempt in range(retries + 1):
        raw = ask_json(llm, messages, temperature=0.8 if style in FIGHTS else 0.5)
        if raw is None:
            return None
        why = problem(raw, p, lines, log, may_lead=silent or closing == "time")
        if not why and style == "banter" and (dirty := DIRTY.search(str(raw.get("text") or ""))):
            why = f"「{dirty[0]}」是脏字，这次一个都不能有：换成比喻或反话"
        if (not why and style in FIGHTS and attempt < retries  # 最后一次不挑句式：总比不说强
                and (same := stock(str(raw.get("text") or ""), [t for who, t in log if who == "我"]))):
            why = f"「{same}」这种句式前面刚用过，整句换个说法，照派给你的骂法写"
        if not why:
            theirs, text, stop, box, ask, mine = (str(raw.get(k) or "").strip()
                                                  for k in ("theirs", "text", "stop", "input", "ask", "mine"))
            mine = mine if own else ""
            return Move(theirs, "" if stop or ask or mine else vary(text, log), stop, box, ask, mine)
        messages = [*messages, Message("assistant", json.dumps(raw, ensure_ascii=False)),
                    Message("user", f"这个回答不能用：{why}。重新回答，只回 JSON。")]
    return None
