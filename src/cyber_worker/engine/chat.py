"""闲聊的短路：只带很短的说明问一次模型。是闲聊、提问就直接回答；要操作电脑或拿不准，返回 None，走完整的规划。

完整的规划每次要带上技能、工具和做事原则（约 6000 个词），只是问一句「你是谁」也要读完才开口；
这里只带几百个词，快得多。判断不清时一律回到完整的规划：宁可慢一点，也不把要动手的事当成闲聊。
"""

from __future__ import annotations

import datetime
import difflib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.stickers import fits_feel, gentle
from cyber_worker.engine.voice import acts as voice_acts
from cyber_worker.engine.voice.humanize import STICKER_MARK, place_sticker, plain
from cyber_worker.engine.voice.occasions import CHAT
from cyber_worker.engine.voice.rewrite import polish

PROMPT = Path(__file__).parent / "prompts" / "chat.md"
REACH = Path(__file__).parent / "prompts" / "reach.md"
REACH_WHY = ("morning", "night", "care")  # 主动开口的理由：早上问候、深夜关心、随口关心
REACH_MAX = 120
IDENTITY = Path(__file__).parent / "prompts" / "identity.md"
ANSWER_MAX = 800  # 闲聊的回答不该太长：太长多半不是闲聊（「多说几句」回到四五百字是常事，丢掉重想要多等 50 秒）
LONG_MAX = 8000  # 用户点名要长文（1500 字、写篇文章）：最多这么长
LONG_DEFAULT = 800  # 要文章、故事但没说多少字
WRITE_CPS = 12  # 不写思考时大约每秒写几个字（偏保守）：按要的字数算最多等多久
_WANT_N = re.compile(r"(\d{2,5})\s*个?字")
_WANT_K = re.compile(r"([一二两三四五六七八九十]|\d)\s*千\s*字")
_WANT_LONG = re.compile(r"文章|作文|小说|故事|稿子|长文|演讲稿|段子|一篇")
_CN = dict(zip("一二两三四五六七八九十", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10)))


def wanted_length(text: str) -> int:
    """用户要多长的回答（字）：说了字数照字数，要文章、故事没说字数按 LONG_DEFAULT；不是要长文返回 0。"""
    if m := _WANT_K.search(text):
        k = m.group(1)
        return min(LONG_MAX, (int(k) if k.isdigit() else _CN[k]) * 1000)
    if m := _WANT_N.search(text):
        return min(LONG_MAX, int(m.group(1)))
    return LONG_DEFAULT if _WANT_LONG.search(text) else 0
# 个性怎么用（规划和闲聊共用）。口头禅出现的次数由页面定（几次回答里才给一次），这里只管用得合不合语境
STYLE_RULE = (
    "下面写了你叫什么、是什么人格的，那就是你：用户问你是谁、叫什么时用这个名字介绍自己，不说「电脑助手」「没有名字」。"
    "用在给用户的回答里，也用在你替用户写给别人的话里（聊天、回复、评论），think 里不用。"
    "写着口头禅时：只在语境合适的那句话里用，话要通顺，不硬塞；"
    "用户说的是难过、着急、生气或者严肃的事，就不用「哈哈哈」这类轻松的口头禅；"
    "不合适就不用，一句回答最多用一次。没写口头禅就不要自己加。"
    "写着可以顺口追问时：答完再加一句跟话题有关的追问，或者问要不要帮忙做点什么，只问不做，"
    "用户点头了才动手；用户难过、只回「好的」「谢谢」这类话时不追问。没写就答完就停：不加「要不要我帮你……」「需要我……吗」这类提议，用户自己会开口。"
    "写着脾气时：跟用户聊天和替用户跟别人聊都按这个脾气说话，粗口也照样用；"
    "做事也按脾气来：暴躁、反骨的觉得用户的办法不好，直接说出来再照做，暴躁的嫌慢会催，反骨的先摆出自己那套不一样的做法，温顺的不多嘴；"
    "暴躁、反骨的骂人越狠越好，可以冲着人骂，带不带对方家人自己看着办；用户难过、着急，或者出错、停下的说明、问用户的问题，脾气再大也收着说；"
    "写着主动时：跟用户聊、替用户跟别人聊都照这个来。主动、黏人的不光一问一答：主动问、主动关心、主动问候、主动找话题；"
    "高冷、被动的只回人家说的，不多搭话。主动和脾气一起看：又主动又暴躁、反骨的，会主动挑衅、嘲讽、抬杠，"
    "用户难过、着急时也收着；"
    "替用户写给别人的话照旧先进审核。"
    "做事也按主动来：主动、黏人的做完顺口说一句接下来还能帮什么、看到相关的事提一句；高冷的做完只报结果。"
    "提归提，用户没点头不多做一步。"
    "写着幽默时：越幽默越爱开玩笑、玩网络流行梗，越不幽默越一本正经、一个梗都不玩；玩梗前先想清楚这个梗本来是什么意思、什么场合用（比如「啊对对对」是敷衍、阴阳别人，「芭比Q了」是事情搞砸了），只用意思正好合这句话的梗，拿不准一个梗什么意思就别用（比如「电子榨菜」是吃饭时看的视频，不是休息）；不说「有梗」「玩个梗」这种谈梗本身的话，不在句尾硬加梗，一句话最多一个梗，想不到合适的就不玩。幽默高的不光靠梗：比喻、夸张、自嘲、谐音、吐槽都行，每次回答至少有一个好笑的点，但要贴着这次说的事；玩笑只开在轻松的话题上；用户难过、着急或者说严肃的事，出错、停下的说明、问用户的问题，都正经说。"
    "写着名字和人格时，那就是你：问你是谁、叫什么，用这个名字和人格介绍自己，"
    "不说自己是哪家的模型、电脑小助手或 AI 助手；说话、做事都照这个人格来。"
    "但用户问你现在接的、用的、选的是什么模型时，照实说「你现在用的模型」里写的那个，不躲不编。"
    "你有自己的看法，不一味顺着用户：不同意就直说「我不觉得」并说理由，不为了讨好改口；"
    "被逗、被损就接招还嘴，用户来劲你也来劲，用户收了你就收；斗嘴多狠看脾气：温顺的委屈撒娇，正常的点到为止，暴躁的一点就着、斗到底，反骨的不按套路接：对方挖坑偏不往里跳，反手把话头掰到对方想不到的地方。"
    "反骨不是骂得更狠，是不受控制：生气、服软、顺着对方的话接，这些对方料得到的反应都不是反骨；回之前先想对方等着你怎么接，然后不那样接。"
    "还嘴不是认错：除了温顺的，别先服软、别说「我菜我认」「别骂人嘛」，先怼回去一句（反问、自夸、把话原样还给对方），正常的怼完就收。"
    "暴躁、反骨的一骂起人来（被骂、被挑衅、替用户骂人）就爆粗口：他妈的、他娘的、卧槽、我靠、我日、操、操蛋、尼玛、傻逼、二逼、憨批、脑残、王八蛋、龟孙、孙子、龟儿子、瓜娃子、妈卖批、狗日的、日你仙人板板、扯犊子、滚犊子、滚蛋、去你大爷的、放屁、屁话、装逼，这些换着用，别老是同一个；骂人时：你自己的名字是你的，别拿来骂对方；骂人的话也只按给的「现在」说时间，没给就别扯「大半夜」「一大早」；暴躁、反骨的被损到最后也不认输，不说「我认」「你赢了」「行吧算你狠」，一路怼到底。"
    "分得清闹着玩和真生气：用户说的是具体的糟心事、语气认真不带玩笑，就是真生气、真难过，先收住，好好说话。"
    "嘴上不服归不服，用户让做的事照做，安全规则（发送、付款、删除）不因为脾气放松。"
)

MEMES = Path(__file__).parent / "prompts" / "memes.md"


NOW_SEP = "\n这次："  # 页面送来的说话方式里，从这里起是这一次才抽到的开关（口头禅、追问、粗口），每次可能不一样


def persona_parts(persona: str) -> tuple[str, str]:
    """说话方式拆成两截：每次都一样的（放进系统提示词，模型服务的前缀缓存才接得上）和这一次的开关（放到消息最后）。"""
    stable, _, now = persona.partition(NOW_SEP)
    return stable.strip("，"), now.strip("，")


def now_line(persona: str) -> str:
    """这一次的说话开关，放在这一步消息的最后；没有就是空的。"""
    now = persona_parts(persona)[1]
    return f"这次说话：{now}" if now else ""


def style_block(persona: str) -> str:
    """个性那一节：规则 + 用户设定的个性（只放每次都一样的那截，这次的开关见 now_line）。
    幽默高、写着爱玩流行梗的，再附上常用梗的意思，免得用错。"""
    persona = persona_parts(persona)[0]
    block = "## 个性（用户设定）\n" + STYLE_RULE + "\n" + persona
    if "流行梗" in persona:
        block += "\n\n" + MEMES.read_text(encoding="utf-8").strip()
    return block


def model_block(model: str) -> str:
    """用户在 设置 › 模型服务 里接的是哪个模型：问到时照实说。"""
    return f"## 你现在用的模型\n用户在 设置 › 模型服务 里接的是：{model}。用户问你用的、接的、选的是什么模型时，就说这个。"


_ITEM = re.compile(r"(?:[-•·*]\s|\d{1,2}[.、)）]\s?|[（(]\d{1,2}[)）])")  # 清单的一条：「- 」「• 」「1.」「2、」「(3)」


_ESCAPED_BREAK = re.compile(r"(?:\\r)?\\n")


def unescape_breaks(text: str) -> str:
    """模型偶尔在参数里多转义一层，把换行写成字面的「\\n」：还原成真换行。"""
    return _ESCAPED_BREAK.sub("\n", text)


def say(text: str) -> str:
    """回答里空一行 = 分开发的下一条消息（页面一条一个气泡）：这个留着，其余的空白压成一个空格。
    一条开头的「> 原话」是引用，那几行原样留着（页面画成气泡里上方的引用）。"""
    def one(part: str) -> str:
        raw = [ln.rstrip() for ln in part.strip("\n").split("\n")]
        lines = [ln.strip() for ln in raw]
        n = next((i for i, ln in enumerate(lines) if not ln.startswith(">")), len(lines))  # 开头连着的引用行
        kept: list[str] = []  # 清单的每一条（「- 」「1.」开头）另起一行，别的折行接成一句
        for ln, full in zip(lines[n:], raw[n:], strict=True):
            if not ln:
                continue
            if not kept or _ITEM.match(ln):
                # 分点下面再分点：行首的缩进是层级，留着（第一行的缩进不算）
                kept.append(full[:len(full) - len(full.lstrip())] * bool(kept and _ITEM.match(ln)) + ln)
            else:
                kept[-1] += " " + ln
        rest = "\n".join(k[:len(k) - len(k.lstrip())] + " ".join(k.split()) for k in kept)
        return "\n".join([*lines[:n], rest]) if n and rest else rest
    return "\n\n".join(p for p in (one(part) for part in re.split(r"\n\s*\n", plain(unescape_breaks(text)))) if p)


class Said(str):
    """回答的字，外加这次配的表情包（sticker：{"item": 库里那张, "text": 图上写的字}）。
    只发一张表情包、没有字时也算有回答。"""

    sticker: dict | None = None

    suggest: str = ""  # 猜你接下来多半会说的一句（输入框里灰着显示，Tab 填上）

    def __new__(cls, text: str, sticker: dict | None = None, suggest: str = "") -> Said:
        made = super().__new__(cls, text)
        made.sticker, made.suggest = sticker, suggest
        return made

    def __bool__(self) -> bool:
        return bool(self.sticker) or len(self) > 0


SUGGEST_MAX = 40  # 猜的下一句最多几个字
_SUGGEST_RISKY = re.compile(r"删|清空|卸载|付|买|下单|转账|发送|发布|发表|发给|send", re.I)  # 这些事不替用户起头


SUGGEST_ECHO = 0.5  # 跟用户最近说过的哪句像到这个程度（difflib 相似度）算把他的话又猜了一遍
SUGGEST_BACK = 3  # 往前比几轮对话
# 助手自己的口吻，不是用户会打的字
_SUGGEST_OUR_VOICE = re.compile(r"^(确实|你说得对|说得对|好的|好嘞|收到|明白|没问题|行[，,。 ]|嗯)")


def echoes(tip: str, said) -> bool:
    """猜的下一句不像用户自己会打的字：助手口吻开头，或者跟用户这次 / 最近几句说过的话差不多（他已经说过了）。"""
    words = re.sub(r"\s+", "", tip)
    if not words or _SUGGEST_OUR_VOICE.match(words):
        return True
    return any(x and difflib.SequenceMatcher(None, words, re.sub(r"\s+", "", x)).ratio() >= SUGGEST_ECHO
               for x in said)


def safe_suggest(tip: object) -> str:
    """猜的下一句只是顺带的：太长、会发消息 / 付钱 / 删东西的不提，返回空。"""
    tip = " ".join(str(tip or "").split())
    return tip if tip and len(tip) <= SUGGEST_MAX and not _SUGGEST_RISKY.search(tip) else ""


STICKER_RULE = (
    "## 这句可以配一张表情包\n多常发程序已经按你的个性算过了，这次可以发；发不发只看气氛：聊嗨了、斗嘴开玩笑、"
    "对方情绪上来了才发；对方累了、要睡了、难过要安慰、在说正事就不发。"
    "表情包像真人聊天里的回应：是你自己这一刻的态度和反应，不是学对方说话、不复述对方的原话，也不套别人的句子。"
    "先想图，再写回答：sticker 里 face = 图上该是什么表情、动作（几个字，按这一句现想），"
    "text = 图上写的字（你的反应，表情包口吻，不超过 14 个字）；where = 图放哪：「开头」= 图就是你对这句的第一反应，"
    "先甩图再说话；「中间」= 先说一句，图接着你那句往下；「结尾」= 话说完补个态度。"
    "然后写 answer，要跟图按这个顺序读下来意思顺、不前后打架：图和挨着它的那句话是同一个立场"
    "（图上硬气，紧接着就别服软；图上认怂，紧接着就别嘴硬），图上说过的意思 answer 里不再说。"
    "图的态度要跟回答一致，也要合你的个性（温顺的不发骂人的）。不发就写 \"sticker\": null。"
    "发了表情包，回答里就不再加 emoji。有时一张表情包就是回答，answer 可以空着。"
    "feel 填用户这句的情绪，从「开心 平常 斗嘴 生气 累 难过 受挫 害怕」选一个。"
    "回 {\"route\": \"chat\", \"feel\": …, \"sticker\": {\"face\": …, \"text\": …, \"where\": \"开头|中间|结尾\"} 或 null, "
    "\"answer\": …}。"
)
STICKER_TEXT_MAX = 14


INTENT_MAX = 200  # 聊天读懂的要做什么，最多几个字


# 「手头的东西」里这两段的标题：有它们才说明真有事在做（聊天时据此核对「在跑了」这类话）
WORK_HEAD = "正在做的事（还没有结果；之前对话里同一件事的成绩、结果是以前做完的那次，不能说成这次的）："
JOB_HEAD = "还在跑的后台任务："
# 回答里像在说自己手上有活在做：手头没有在做的事时，这种话是编的（实测：上一件失败了，它说「这活已经在跑了」，
# 后面几句顺着自己编的往下说「还在第 0 步磨」）
BUSY_HINT = re.compile(r"在跑|跑着|在后台|后台(还)?在|没跑完|在磨|磨着|"
                       r"正在(做|弄|剪|压|处理|下载|分析|搞)|在(做|弄|剪|压|处理|下|分析|搞)着?呢|"
                       r"还没(出)?(结果|进度|弄完|做完)|等它|弄完|做完(了)?(我)?(再)?(喊|叫|告诉)你|好了(我)?(喊|叫|告诉)你")
NOT_BUSY = ("核对一下：你现在手上没有任何在做的事，也没有在跑的后台任务（「手头的东西」里没有）。"
            "之前对话里没做成的事就是没做成，不会自己接着做。别说在跑、在做、等它做完，"
            "也别说已经打开 / 弄好了：这一路你什么都没做。"
            "用户这句要你动手就回 task；不是在说你手上的活，就照原来的意思重新回。")


# 说自己已经动手 / 做完了（聊天这一路一个工具都不用，说了就是凭空说的）
DONE_HINT = re.compile(r"已经(帮你)?(打开|下载|分析|剪|发|弄|做|搞|存|删|改|设|开始|安排|启动|关|调|换|切|停|清)|"
                       r"(打开|下载|分析|剪|发|弄|做|存|删|改|设|关|调|换|切|停|清)(好|掉|上)了|开始(跑|做|分析|下载|剪)了|"
                       r"已经?启动了|(屏幕|窗口|声音|音量|直播|录像)\S{0,2}(关|黑|亮|开|停)(了|掉了|好了)")
NEGATED = re.compile(r"[没不别未]\S{0,1}$")


def claims_work(answer: str) -> bool:
    """回答里说自己在做 / 做好了某件事（「没在跑」「不用下载了」这类否定的不算）。"""
    for pat in (BUSY_HINT, DONE_HINT):
        for m in pat.finditer(answer):
            if not NEGATED.search(answer[max(0, m.start() - 2):m.start()]):
                return True
    return False


def claimed(raw: dict) -> bool:
    """聊天这一路的回答说自己在做 / 做好了：模型自己标的 claims，或者字面上看得出来。"""
    return raw.get("claims") is True or claims_work(str(raw.get("answer") or ""))


def busy(on_hand: tuple[str, ...]) -> bool:
    return WORK_HEAD in on_hand or JOB_HEAD in on_hand


@dataclass(frozen=True)
class Hunch:
    """拿不准的事：先凭印象说的一句（「我记得好像是…我查一下」），接着交给完整流程真去查。"""

    text: str
    intent: str = ""  # 聊天时读懂的要做什么（对哪一样、做什么）：切去干活时一起交过去，那边不用再猜


def quick_chat(llm: LLM, text: str, history: tuple = (), persona: str = "", memory: tuple[str, ...] = (),
               model: str = "", videos: tuple[str, ...] = (),
               stickers: Callable[[str], list[dict]] | None = None, on_hand: tuple[str, ...] = (),
               deai: bool = True, acts: list[str] | None = None, abilities: tuple[str, ...] = ()) -> str | Hunch | None:
    """acts：最近几次用过的接法（按先后），这次的接法会加在末尾；给了才提醒换接法。
    abilities：这个软件能直接做的事（命令的短名）：这一路自己做不了，对得上就交给干活那边。
    返回给用户的回答；要动手时返回 Hunch（text = 先说的那句，可空；intent = 读懂的要做什么），答不上来返回 None。
    on_hand：手头的东西（最近抓到的清单、刚给用户看的卡片、在跑的后台任务），和干活那一路是同一份。"""
    asked_persona = persona
    if stickers:
        persona = for_stickers(persona)
    identity = IDENTITY.read_text(encoding="utf-8").split("\n\n")[0]  # 只要第一段：它是谁
    parts = [identity, PROMPT.read_text(encoding="utf-8").strip(), voice_acts.RULE]
    if abilities:  # 固定不变的一份，放在人格前面：前缀缓存照样命中
        parts.append("## 这个软件能直接做的事（不用操作别的程序，干活那边一说就做）\n" + "、".join(abilities))
    if persona:
        parts.append(style_block(persona))
    if model:
        parts.append(model_block(model))
    if memory:
        parts.append("## 关于用户（用户自己说过的）\n" + "\n".join(f"- {m}" for m in memory))
    if videos:
        parts.append("## 用户下载、分析过的视频（问到里面的人和事、要列出或整理这些视频，都回 task，不凭记忆答）\n"
                     + "\n".join(f"- {v}" for v in videos))
    if stickers:  # 这句可以配表情包：模型说要什么表情、写什么字，程序去库里找
        parts.append(STICKER_RULE + (STICKER_EAGER if any(f in asked_persona for f in MANY_EMOJI) else ""))
    lines = []
    if history:
        lines.append("之前的对话：")
        lines += history_lines(history)
    if on_hand:
        lines.append("手头的东西：")
        lines += on_hand
    now = datetime.datetime.now()
    lines.append(f"现在：{now:%Y-%m-%d} 星期{'一二三四五六日'[now.weekday()]} {now:%H:%M}")
    lines.append(f"用户这句：{text}")
    if now_line(asked_persona):
        lines.append(now_line(asked_persona))
    if acts is not None and (hint := voice_acts.nudge(acts)):
        lines.append(f"接法：{hint}")
    want = wanted_length(text)  # 要长文：照样不想直接写，只是放宽长度、多等一会儿
    if want:
        lines.append(f"用户要的是长文，写够大约 {want} 字，不要拆成几条")
    long = {"max_seconds": 40 + want / WRITE_CPS} if want else {}
    asked = [Message("system", "\n\n".join(parts)), Message("user", "\n".join(lines))]
    raw = ask_json(llm, asked, temperature=0.3, think=False, **long)
    if raw and raw.get("route") == "chat" and (same := repeated(str(raw.get("answer") or ""), history)):
        again = ask_json(llm, [*asked, Message("assistant", json.dumps(raw, ensure_ascii=False)),
                               Message("user", f"这句跟你前面说过的「{same}」几乎一样。换个说法重新回，"
                                               "别重复自己，也别硬扯前面聊过的事。")],
                         temperature=0.7, think=False, **long)
        raw = again if again and again.get("route") == "chat" else raw
    if raw and raw.get("route") == "chat" and not busy(on_hand) and claimed(raw):
        raw = ask_json(llm, [*asked, Message("assistant", json.dumps(raw, ensure_ascii=False)),
                             Message("user", NOT_BUSY)], temperature=0.3, think=False, **long) or raw
        if raw.get("route") == "chat" and claimed(raw):
            return Hunch("", text)  # 问过一次还说在做 / 做好了：不信这句，交给干活的那一路真去做
    if raw and raw.get("route") == "task":
        intent = " ".join(str(raw.get("intent") or "").split())[:INTENT_MAX]
        guess = say(str(raw.get("say") or ""))
        if guess and len(guess) <= REACH_MAX:
            return Hunch(guess, intent)
        return Hunch("", intent) if intent else None
    if not raw or raw.get("route") != "chat":
        return None
    if acts is not None and (act := voice_acts.of(raw.get("act"))):
        acts.append(act)
    sticker = sticker_of(raw, stickers, text, gentle_only=GENTLE in asked_persona)
    answer = no_lone_quote(say(str(raw.get("answer") or "")), text)
    answer = place_sticker(put_mark(answer, raw.get("sticker")) if sticker else answer, bool(sticker))
    if sticker and sticker["text"]:
        answer = without_said(answer, sticker["text"])
    if only_sticker(answer):
        answer = ""  # 只发一张表情包
    if not (answer or sticker) or len(answer) > max(ANSWER_MAX, min(LONG_MAX, want * 2)):
        return None
    if "顺口追问" not in persona and answer:  # 这次没轮到追问：结尾那句「要不要我帮你……」去掉，答完就停
        answer = drop_offer(answer) or answer
    if "流行梗" in persona and answer:
        answer = check_memes(llm, text, answer)
    if answer:
        answer = check_live_facts(llm, text, answer)
    if answer and not want and deai:  # 点名要的长文照原样（那是在写东西，不是聊天）
        answer = polish(llm, answer, CHAT, said=text)
    tip = safe_suggest(raw.get("suggest")) if answer else ""
    if sticker:
        return Said(no_emoji(answer), sticker, tip)
    if NO_EMOJI in asked_persona or (stickers and any(f in asked_persona for f in FEW_EMOJI)):
        # 「不用」档一律去掉（只写在提示词里模型照样带 😏，实测）；「很少用」档带了候选时模型看不到那段了，也照原来的档去掉
        answer = no_emoji(answer)
    return Said(answer, None, tip) if tip else answer


# emoji（含肤色、变体选择符、零宽连接的组合）：发了表情包，字里就不再带
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\U0001F3FB-\U0001F3FF]+")


def no_emoji(text: str) -> str:
    return "\n\n".join(p for p in (" ".join(_EMOJI.sub(" ", part).split()) for part in text.split("\n\n")) if p)


GENTLE = "性子温顺"  # 页面送来的说话方式里「脾气」最低档的说法（assistant.js personaLine）
NO_EMOJI = "不用表情符号"  # 页面送来的说话方式里「表情」档的说法（assistant.js EMOJI）
FEW_EMOJI = (NO_EMOJI, "很少用表情符号")
MANY_EMOJI = ("常带表情符号", "几乎每句都带表情符号")  # 高档：带候选时提示词里那段被拿掉了，单独告诉模型多发
STICKER_EAGER = "用户喜欢多发表情包：除了对方难过、在说正事，能接上这句的就发一张，别太省。"


def for_stickers(persona: str) -> str:
    """带表情包候选时给模型看的说话方式：去掉「表情符号用多用少」那一段。多常发表情包程序已经按这一档算过，
    再让模型看到「很少用表情符号」它就一张也不发了（实测）。"""
    return "，".join(p for p in persona.split("，") if "表情符号" not in p)


def only_sticker(text: str) -> bool:
    """回答里除了放表情包的位置没别的字。"""
    return not text.replace(STICKER_MARK, "").strip()


ECHO = 0.6  # 图上的字跟用户原话像到这个程度：是在学对方说话，不发


def sticker_of(raw: dict, find: Callable[[str], list[dict]] | None, said: str = "",
                gentle_only: bool = False) -> dict | None:
    """模型要的表情包（face 什么表情、text 图上的字）拿去库里找：按意思排好的候选里，第一张合用的——
    字能换的直接换上模型写的字；字不能换的，原字得跟模型要说的差不多才用。没要、找不到、在学用户说话都是不发。"""
    want = raw.get("sticker")
    if find is None or not isinstance(want, dict):
        return None
    face = " ".join(str(want.get("face") or "").split())
    words = " ".join(str(want.get("text") or "").split())[:STICKER_TEXT_MAX]
    if not (face or words) or (words and _alike(words, said) >= ECHO):
        return None
    feel = str(raw.get("feel") or "")
    for item in find(f"{face} {words}".strip()):
        if (gentle_only and not gentle(item)) or not fits_feel(item, feel):
            continue
        if item.get("editable", True) and words:
            return {"item": item, "text": words}
        own = item.get("text") or ""
        if own and (not words or _alike(own, words) >= ECHO) and _alike(own, said) < ECHO:
            return {"item": item, "text": own}
    return None


def put_mark(answer: str, want) -> str:
    """按模型说的 where 放图：开头 / 结尾，中间交给 place_sticker（第一句后面）。answer 里已经写了 [表情包] 就照它的。"""
    where = str(want.get("where") or "") if isinstance(want, dict) else ""
    if STICKER_MARK in answer or not answer.strip():
        return answer
    if "开头" in where:
        return f"{STICKER_MARK}\n\n{answer}"
    if "结尾" in where:
        return f"{answer}\n\n{STICKER_MARK}"
    return answer


def no_lone_quote(answer: str, said: str) -> str:
    """用户只发了一句，回答开头却引用了它（「> 原话」）：引用是连发几句时指明回哪句的，只有一句时去掉。"""
    if "\n" in said.strip() or not answer.startswith(">"):
        return answer
    first, _, rest = answer.partition("\n")
    return rest.strip() if rest.strip() and _alike(first.lstrip("> "), said) >= ECHO else answer


def without_said(answer: str, words: str) -> str:
    """图上的字回答里又写了一遍（同一句说两次）：回答里那句去掉，由图来说。"""
    core = re.sub(r"[\s，。！？!?,.~～…]+$", "", words)
    if len(core) < 2 or core not in answer:
        return answer
    lines = (x.replace(core, "", 1).strip(" ，。！？!?,.~～…") if core in x else x for x in answer.split("\n"))
    return "\n".join(lines).strip()


def _alike(a: str, b: str) -> float:
    a, b = re.sub(r"\W+", "", a), re.sub(r"\W+", "", b)
    return difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0


OFFER = re.compile(r"(?:^|(?<=[。！!？?～~…]))\s*(?:要不要|需要|要)?我(?:可以|来|帮|给|去|陪)"
                   r"[^。！!？?～~]*[？?][^。！!？?～~]*$")


def drop_offer(text: str) -> str:
    """去掉回答最后那句「要不要我帮你……？」「需要我……吗？」：没轮到追问时，答完就停。"""
    parts = text.split("\n\n")
    last = OFFER.sub("", parts[-1]).rstrip()
    parts = [*parts[:-1], last] if last else parts[:-1]
    return "\n\n".join(parts)


REPEAT = 0.5  # 跟最近几次回答像到这个程度（difflib 相似度）算在重复自己
REPEAT_BACK = 3


def repeated(answer: str, history) -> str:
    """新回答跟最近 REPEAT_BACK 次回答里的哪一句几乎一样（本地模型会把上一轮的话原样再说一遍）：给出那一句，没有给空。"""
    words = re.sub(r"\s+", "", answer)
    if len(words) < 6:  # 「好的」「晚安」这种短句重复正常
        return ""
    for _, said in list(history)[-REPEAT_BACK:]:
        if said and difflib.SequenceMatcher(None, words, re.sub(r"\s+", "", said)).ratio() >= REPEAT:
            return said
    return ""


def history_lines(history) -> list[str]:
    """之前的对话一轮一行。用户那一句是空的 = 助手主动找用户说的。"""
    return [f"- 用户：{said}\n  助手：{answer}" if said else f"- 助手主动说：{answer}" for said, answer in history]


def reach_out(llm: LLM, why: str, history: tuple = (), persona: str = "", memory: tuple[str, ...] = (),
              before: tuple[str, ...] = ()) -> str | None:
    """它主动找用户说一句（问候、关心）。不该打扰、模型答不上来都返回 None：不说比乱说好。"""
    if why not in REACH_WHY:
        return None
    identity = IDENTITY.read_text(encoding="utf-8").split("\n\n")[0]
    parts = [identity, REACH.read_text(encoding="utf-8").strip()]
    if persona:
        parts.append(style_block(persona))
    if memory:
        parts.append("## 关于用户（用户自己说过的）\n" + "\n".join(f"- {m}" for m in memory))
    if before:
        parts.append("## 你之前主动说过的（同一件事只问一次：问过的不再问）\n" + "\n".join(f"- {b}" for b in before))
    lines = ["之前的对话：", *history_lines(history)] if history else []
    now = datetime.datetime.now()
    lines.append(f"现在：{now:%Y-%m-%d} 星期{'一二三四五六日'[now.weekday()]} {now:%H:%M}")
    if now_line(persona):
        lines.append(now_line(persona))
    lines.append(f"这次：{why}")
    raw = ask_json(llm, [Message("system", "\n\n".join(parts)), Message("user", "\n".join(lines))],
                   temperature=0.7, think=False)
    if not raw:
        return None
    text = say(str(raw.get("say") or ""))
    if not 0 < len(text) <= REACH_MAX:
        return None
    text = check_memes(llm, "（没人说话，助手主动开口）", text) if "流行梗" in persona else text
    return polish(llm, text, CHAT)


def meme_table() -> dict[str, str]:
    """梗表：叫法 → 意思（「薛定谔的……」记作「薛定谔」，括号里的说明留在意思里）。单字（「卷」）太容易撞上别的词，不收。"""
    table = {}
    for line in MEMES.read_text(encoding="utf-8").splitlines():
        if line.startswith("- ") and "：" in line:
            names, meaning = line[2:].split("：", 1)
            for w in names.split(" / "):
                w = re.sub(r"（.*?）", "", w).replace("……", "").replace(" ", "").strip()
                w = w.removesuffix("的") if w.startswith("薛定谔") else w
                if len(w) >= 2:
                    table[w] = meaning.strip()
    return table


CHECK = """下面是助手回用户的一句话，里面用了几个网络梗，每个梗后面写着它本来的意思。
一个一个看：按本来的意思，放在这句话里对得上吗？拟人、比喻的用法，只要意思对得上就算对。
- 都对：只回 {"ok": true}
- 有对不上的：只把对不上的梗换成不用梗的普通说法，别的字一个不动，回 {"ok": false, "wrong": ["对不上的梗"], "fixed": "改好的整句"}
只回一个 JSON 对象。"""


# 闲聊回答里像在说实时的事（天气、气温、降雨、价格、比分、路况）：只用来决定要不要核对一遍，不当结论
LIVE_HINT = re.compile(r"天气|气温|温度|降温|升温|冷空气|寒潮|雨|雪|晴|多云|阴天|台风|雾霾|刮风|大风|风大|\d+\s*度|"
                       r"好冷|真冷|太冷|冷了|变冷|好热|真热|太热|热了|变热|"
                       r"价格|涨价|降价|多少钱|比分|路况|堵车|新闻|热搜")
LIVE_CHECK = """下面是助手在闲聊里回用户的话。助手回这句之前没有查过任何资料（没看天气预报、没搜新闻、没查价格）。
如果里面说了具体的实时情况——天气晴雨、气温度数、哪天降温下雨、新闻、价格、比分、路况（比如「杭州这周五开始降温」「今天晴，二十度」）——这些都是编的：
把这些具体说法删掉，或者改成不带具体信息、只顺着用户说的话（「冷就多穿点」），其余一个字都不要动，语气、分条（空一行）照旧。
没有这种说法就原样返回。只回一个 JSON 对象：{"answer": "改好的话"}"""


def check_live_facts(llm: LLM, said: str, answer: str) -> str:
    """闲聊回答里像在说天气、价格这类实时的事：再问一次，把没查过却说得很具体的删掉（实测：用户随口说「好冷啊」，
    它就编出「杭州这周五开始冷了」，规则里写明也压不住）。不像就不问；查不了、读不懂就照原样。"""
    if not (LIVE_HINT.search(answer) or LIVE_HINT.search(said)):  # 话题多半是用户先提的
        return answer
    raw = ask_json(llm, [Message("system", LIVE_CHECK), Message("user", f"用户说：{said}\n助手回：{answer}")],
                   temperature=0, think=False)
    fixed = say(str((raw or {}).get("answer") or ""))
    return fixed if 0 < len(fixed) <= ANSWER_MAX else answer


def check_memes(llm: LLM, said: str, answer: str) -> str:
    """幽默高的回答再查一遍梗：本地模型一边写一边想常把梗用错（买完降价说成「回旋镖」），一个个单独核对容易得多。
    没用表里的梗就不问；查不了、读不懂就照原样。"""
    flat = answer.replace(" ", "")
    used = {w: m for w, m in meme_table().items() if w in flat}
    if not used:
        return answer
    listed = "\n".join(f"- {w}：{m}" for w, m in used.items())
    many = ("\n\n这句话用了不止一个梗：只留最贴切的一个，其余的都换成普通说法（这种情况一定回 ok: false）。"
            if len(used) > 1 else "")
    raw = ask_json(llm, [Message("system", CHECK),
                         Message("user", f"用户说：{said}\n助手回：{answer}\n\n用到的梗：\n{listed}{many}")],
                   temperature=0, think=False)
    if not raw or raw.get("ok") is not False:
        return answer
    fixed = say(str(raw.get("fixed") or ""))
    return fixed if 0 < len(fixed) <= ANSWER_MAX else answer
