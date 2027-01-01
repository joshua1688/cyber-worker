"""写好的东西交给用户之前的核对（output validation）：能由程序数清楚的，不靠模型自觉。

- 字数上限：用户说了「多少字以内」，超了就退回重写。
- 没填的空：给用户照抄去发的话里留着「XX」「（填日期）」，发出去就闹笑话。
- 数字：自己列的算式重算一遍；另起的一件事里不该有前面那件的数字（figures）。
- 又要一遍：用户把一件事原样再要一次，是要一份完整的；历史里那一轮不给模型看，也不拿来判「重复自己」。
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from pypinyin.constants import PHRASES_DICT

from cyber_worker.engine.request_match import same_request
from cyber_worker.engine.voice import arithmetic, budget, figures, health_figures, limits, list_check, thinking_aloud
from cyber_worker.engine.voice.budget import over_budget
from cyber_worker.engine.voice.consistency import daily_mismatch, near_duplicates

_MOST = re.compile(r"(?:不超过|不要超过|别超过|最多|控制在|少于|不到)\s*(\d{1,4})\s*个?字|"
                   r"(\d{1,4})\s*个?字\s*(?:以内|之内|以下|内)")
_CN_DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"两": 2}
_COUNT = r"(\d{2,4}|[一二两三四五六七八九]百(?:[一二三四五六七八九]十?)?|[一二两三四五六七八九]?十)"
_ABOUT = re.compile(rf"(?:大概|大约|差不多|约)\s*{_COUNT}\s*个?字|{_COUNT}\s*个?字\s*(?:左右|上下|的|吧)")
NEAR = 0.15       # 「300 字左右」差这么多以内算对
ALOUD_FROM = 80  # 这么长的回答里才查边写边改主意的话：聊天时一句「等等，你说啥」是正常的
ABOUT_MAX = 1000  # 比这长的不为了字数整篇重写
_BLANK = re.compile(r"(?<![A-Za-z0-9])[XxＸ×]{2,}(?![A-Za-z0-9])|某某|[○〇]{2,}|_{3,}|"
                    r"[（(\[【{]\s*(?:填|写上?|此处|这里|[你您]的|贵?公司名|对方的?|具体)[^）)\]】}]{0,12}[）)\]】}]|"
                    r"[\[【]\s*(?:姓名|名字|部门|电话|日期|时间|原因|地点|金额|公司|称呼)\s*[\]】]")
_WANTS_BLANK = re.compile(r"模板|模版|范本|填空|[XxＸ×]{2,}|某某")  # 用户自己要留空的、自己就这么写的
_MARKS = re.compile(r"[\s\W_]+")
AGAIN = 0.92      # 和之前那句像到这样算原样又要一遍
_ASIDE = re.compile(r"[（(][^（()）]*[）)]")
SAID_SHARE = 0.4    # 一条里这么多是用户的原话：写的是他说的那件事
AGAIN_FROM = 12   # 短句（「在干嘛」）说几遍都正常


OVER_BUDGET = "你自己写着「{}」：上限是硬条件，超了的每一处都换掉最贵的那样，没超的别动；实在办不到才照实说差多少"
OVER_UNSAID = "{}，却没说：换成没超的；没有就写明超了多少，不能说它合适，也别推荐它"


def most_chars(text: str) -> int:
    """用户给的字数上限；没说是 0。"""
    m = _MOST.search(text)
    return int(m.group(1) or m.group(2)) if m else 0


def about_chars(text: str) -> int:
    """用户说的「多少字左右」；没说是 0。"""
    m = _ABOUT.search(text)
    if not m or most_chars(text):
        return 0
    said = m[1] or m[2]
    if said.isdigit():
        return int(said)
    if "百" in said:
        hundreds, _, rest = said.partition("百")
        return _CN_DIGIT[hundreds] * 100 + (_CN_DIGIT[rest[0]] * 10 if rest else 0)
    return _CN_DIGIT.get(said[0], 1) * 10


def blank(answer: str) -> str:
    """写好的话里留着没填的空：给出那一处，没有是空的。"""
    m = _BLANK.search(answer)
    return m.group(0) if m else ""


_DAYS = re.compile(r"(\d{1,2}|[两三四五六七八九十])\s*天(?!前|后|内|以内|没|不)[^，。！？\n]{0,8}?"
                   r"(?:计划|安排|食谱|餐|行程|课表|方案)|"
                   r"(?:一周|一星期|每周)的?[^，。！？\n最瘦减掉]{0,6}?(?:计划|食谱|餐|课表|安排)")
_WEEKDAY = "[一二三四五六日天]"
_DAY_MARK = re.compile(rf"(?:^|[\n。；;])[\s#*【\-•|]*(?:"
                       rf"(?:周|星期)({_WEEKDAY}(?:\s*[、,，/和到至~～–-]?\s*(?:周|星期)?{_WEEKDAY})*)|"
                       r"第\s*(\d+|[一二三四五六七八九十])\s*天|Day\s*(\d+))", re.I)
_SPAN = re.compile(rf"({_WEEKDAY})\s*[到至~～–-]\s*(?:周|星期)?({_WEEKDAY})")
_EACH_DAY = re.compile(r"每天|每日|每顿|三餐|食谱|餐")
_WEEK = "一二三四五六日"
_CN = {c: i for i, c in enumerate("一二三四五六七八九十", 1)} | {"两": 2}
DAYS_MAX = 14


def _weekdays(mark: str) -> set[int]:
    """「一三五」「一到五」「六、周日」说的是哪几天。"""
    mark = mark.replace("天", "日")
    days = {_WEEK.index(c) for c in mark if c in _WEEK}
    for m in _SPAN.finditer(mark):
        days |= set(range(_WEEK.index(m[1]), _WEEK.index(m[2]) + 1))
    return days


def days_missing(text: str, answer: str) -> str:
    """用户要一份几天的安排，却没一天一天写全：说清缺多少，没有是空的。
    几天合着写的（周一三五：…）：用户要的是每天、每餐的内容时不算数，别的（运动、值班）算。"""
    m = _DAYS.search(text)
    if not m:
        return ""
    want = 7 if not m[1] else int(m[1]) if m[1].isdigit() else _CN[m[1]]
    each, week, numbered = _EACH_DAY.search(text), set(), set()
    for d in _DAY_MARK.finditer(answer):
        if d[1]:
            days = _weekdays(d[1])
            week |= days if len(days) == 1 or not each else set()
        else:
            n = d[2] or d[3]
            numbered.add(int(n) if n.isdigit() else _CN[n])
    got = max(len(week), len(numbered))
    if not 2 <= want <= DAYS_MAX or got >= want:
        return ""
    return f"用户要的是 {want} 天的，这份只分开写了 {got} 天：一天一天写全，每天开头写周几或第几天，每天的内容要有不同"


_CALLED = re.compile(r"我(?:在[^，。；\n]{0,10})?(?:的?名字)?就?叫做?\s*「?"
                     r"([\u4e00-\u9fff]{2,4}?)」?(?=[，。,；;！!、\s）)]|$)")
_NICKNAME = re.compile(r"(?:^|[\s「（(，。、：@\-•*])([小老阿][\u4e00-\u9fff])(?=[：:」]|\s*(?:说|问|回)[：:「])", re.M)


def other_names(text: str, answer: str, before: Iterable[str], mine: str = "") -> list[str]:
    """answer 里只在前面别的事里出现过的人名（用户在那件事里报的名字、那里面说话的人）。mine：助手自己的人格，里面的名字不算。"""
    if not figures.stands_alone(text):
        return []
    old = {n for b in before for found in (_CALLED, _NICKNAME) for n in found.findall(b)}
    return sorted(n for n in old if n in answer and n not in text and n not in mine)


# 拿研究、机构的说法当依据
_PROOF = re.compile(r"(?<!没)(?<!没有)(?:出处|有据可查|(?:给|要|有|附|带|标|列)[^，。！？\n]{0,4}(?:来源|依据)"
                    r"|依据是(?:什么|哪)|哪(?:一)?条(?:规定|法律|法规|法条))")


# 直接叫它上网查：哪怕是常识也得真去查
_LOOK_ONLINE = re.compile(r"(?<!不用)(?<!不要)(?<!不必)(?<!别)(?<!没)(?<!能)(?:上网|网上|联网)"
                          r"(?:去|帮我|给我|再|先)?(?:查|搜)(?!到|过|的|不)")


def wants_proof(text: str) -> bool:
    """用户自己说了要凭据、要上网查，或者问药：得查过才能答。"""
    return bool(_PROOF.search(text) or _LOOK_ONLINE.search(text)) or health_figures.drug_question(text)


_CITED = re.compile(r"(?:研究|临床试验|综述|荟萃分析|论文|期刊|指南)"
                    r"(?:也|都|已经)?(?:表明|显示|发现|支持|证明|证实|认为|建议|推荐)"
                    r"|(?:19|20)\d\d\s*年[^。！？\n]{0,20}(?:研究|综述|论文|指南|期刊|标准)"
                    r"|(?:学会|协会|药监局|卫健委|大学|世卫组织|WHO|FDA|CDC)[^，。！？\n]{0,8}(?:标准|指南|推荐|批准|综述|的数据)"
                    r"|《[^》\n]{2,40}(?:法|法典|条例|办法|规定|解释)》[^。！？\n]{0,6}第\s*[一二三四五六七八九十百零\d]+\s*条")


def unread_sources(answer: str, known: Iterable[str]) -> str:
    """回答拿来当依据的研究、机构、法条，用户没提过、以前读到的里也没有：返回那一句，没有是空的。"""
    old = "\n".join(known)
    return next((m[0] for m in _CITED.finditer(answer) if m[0] not in old), "")


_ITEM = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.、)）])\s*(.+)$")
# 说事情做成了什么样的小句
_OUTCOME = re.compile(r"^(?:并|且|均|都)?(?:已|对齐|明确|确认|达成|输出|形成|顺利|圆满)|(?:完成|完毕|到位|初稿|一致|上线|通过)$")


def _pairs(text: str) -> set[str]:
    words = _MARKS.sub("", text)
    return {words[i:i + 2] for i in range(len(words) - 1)}


def padded(text: str, answer: str) -> str:
    """照用户说的事写成一条条，后面又替他添了结果（他说「开了会」，写成「参加会议，明确后续方向」）：添的那一小句，没有是空的。"""
    told = _pairs(text)
    for item in _ITEM.findall(answer):
        first, *rest = [c for c in re.split(r"[，。；,;]", item) if c.strip()] or [""]
        mine = _pairs(first)
        if not mine or len(mine & told) < SAID_SHARE * len(mine):
            continue
        for c in rest:
            if _OUTCOME.search(c.strip()) and not _pairs(c) & told:
                return c.strip()
    return ""


_ASKS_REPLY = re.compile(r"怎么回|怎么哄|怎么说|回什么|帮我回|回复|道歉")
_MY_FAULT = re.compile(r"我[^。！？\n]{0,16}(?:没(?:有)?(?:回|接|去|到|做|告诉|跟[^，。]{1,4}说)|"
                       r"忘了|忘记|迟到|来晚|放[^，。]{0,3}鸽子|"
                       r"说错|说重|吼了?|凶了?|骗了?|弄丢|弄坏|搞砸)")
_SORRY = re.compile(r"对不起|抱歉|不好意思|我错了|是我不对|是我的错|我的错|怪我|我不该|跟你道歉|给你道歉|赔不是|sorry", re.I)
_QUOTED = re.compile(r"「([^」]+)」|“([^”]+)”|\"([^\"\n]+)\"")


def no_apology(text: str, answer: str) -> bool:
    """用户自己有错在先、来问怎么回对方：教他说的那些话里一句道歉都没有。"""
    if not _ASKS_REPLY.search(text) or not _MY_FAULT.search(text):
        return False
    lines = ["".join(m) for m in _QUOTED.findall(answer)]
    return bool(lines) and not any(_SORRY.search(x) for x in lines)


_FOLLOW_UP = re.compile(r"(?:明日|明天|次日|下一步|后续|下周|下阶段)(?:的)?(?:工作)?(?:计划|安排|打算|待办)")
_TELLS_FOLLOW_UP = re.compile(r"明天|明日|下一步|后续|接下来|之后|下周|下个?月|计划|打算|安排|待办")
_HEAD = re.compile(r"^\s*(?:#{1,6}\s|\*\*|【|[一二三四五六七八九十]+[、.]|\d+[.、]).{0,24}$|^.{0,20}[:：]\s*$")
_NUMERAL = re.compile(r"^(\s*(?:#{1,6}\s*)?(?:\*\*|【)?)([一二三四五六七八九十])(?=[、.])")
_DIGIT = re.compile(r"^\s*\d+[.、)）]")
_ROW = re.compile(r"^\s*(?:[-•]|\*\s|\d+[.、)）])")
_ORDER = "一二三四五六七八九十"


def _says_follow_up(text: str) -> bool:
    """用户自己说了往后的事。「写了下周的测试计划」是他做完的一件事，不算：做过的写成「……了」。"""
    return any(_TELLS_FOLLOW_UP.search(c) and not re.match(r"\s*[^，。；\n]{0,4}了", c)
               for c in re.split(r"[，。；：:,;\n]", text) if c.strip())


def _starts_part(line: str, digits: bool) -> bool:
    return bool(_DIGIT.match(line)) if digits else bool(_HEAD.match(line)) and not _ROW.match(line)


def _follow_up_part(text: str, answer: str) -> tuple[int, int] | None:
    """照用户说的事写材料，却多写了一节「明日计划」，而他没说往后要做什么：这一节是第几行到第几行。"""
    if not _WRITE_UP.search(text) or _says_follow_up(text):
        return None
    lines = answer.split("\n")
    for i, line in enumerate(lines):
        if _FOLLOW_UP.search(line) and _HEAD.match(line):
            digits = bool(_DIGIT.match(line))  # 用 1. 2. 编的小节：到下一个数字为止
            end = next((j for j in range(i + 1, len(lines)) if _starts_part(lines[j], digits)), len(lines))
            return i, end
    return None


def without_follow_up(text: str, answer: str) -> str:
    """去掉替用户编的那一节计划，后面几节的序号往前挪。"""
    part = _follow_up_part(text, answer)
    if not part:
        return answer
    lines = answer.split("\n")
    numbered = _NUMERAL.match(lines[part[0]])
    rest = lines[part[1]:]
    if numbered:
        rest = [_NUMERAL.sub(lambda m: m[1] + _ORDER[max(0, _ORDER.index(m[2]) - 1)], x) for x in rest]
    return re.sub(r"\n{3,}", "\n\n", "\n".join([*lines[:part[0]], *rest])).strip()


def length_range(text: str) -> tuple[int, int]:
    """用户要的字数：（最少, 最多）；没说、长到不为字数删改的是 (0, 0)。"""
    if most := most_chars(text):
        return round(most * 0.6), most
    about = about_chars(text)
    return (round(about * (1 - NEAR)), round(about * (1 + NEAR))) if 0 < about <= ABOUT_MAX else (0, 0)


def as_told(text: str, answer: str, before: Iterable[str] = ()) -> str:
    """改不掉的由程序收拾：串进用户词里的字去掉，替他添的结果去掉。"""
    before = list(before)
    answer = ask_instead(text, without_follow_up(text, answer), before)
    for said, wrote in grafted(text, answer, before):
        answer = answer.replace(wrote, said)
    while extra := padded(text, answer):
        shorter = re.sub(rf"[，；,;]\s*{re.escape(extra)}", "", answer, count=1)
        if shorter == answer:
            break
        answer = shorter
    return answer + budget.confess(text, answer)


# 写用户自己经历的材料；广告、写给别人的信不算
_OWN_RECORD = re.compile(r"简历|履历|自我介绍|个人介绍|自荐|求职信|述职|日报|周报|月报|(?:工作|个人|年终|季度|实习)总结|工作汇报")
_REWRITTEN = re.compile(r"^[^，。\n]{0,12}(?:改好|改后|改完|修改后|优化后|新版|完整版|成稿)[^\n]{0,40}$", re.M)
# 往大了说的话：本事、担子、成绩
_UPGRADE = re.compile(r"独立|主导|牵头|带领|统筹|全面负责|带(?:过)?(?:人|团队)|管理(?:过)?(?:团队|\d+\s*人)|"
                      r"扛[^，。；\n]{0,3}(?:指标|业绩)|"
                      r"精通|擅长|(?:全|完整)(?:流程|链路)|从\s*0\s*到\s*1|丰富[^，。；\n]{0,4}经验|"
                      r"显著|大幅|荣获|超额|(?:提升|增长|提高|降低)了")
_LISTED = re.compile(r"(?:包括|涵盖|涉及|例如|比如)\s*([^，。；;\n【\[]+)")
_TO_FILL = re.compile(r"【[^】\n]*】|\[[^\]\n]*\](?!\()")
INVENTED = ("「{}」用户没说过：写他自己的经历只用他说过的事，本事、担子、成绩一样都不替他加；"
            "想知道的写成【问：…】让他自己填")
INVENTED_SHOWN = 4


def _record_part(answer: str) -> int:
    """成稿从哪里开始：前面讲「哪里扣分」的点评不算。"""
    heads = list(_REWRITTEN.finditer(answer))
    return heads[-1].end() if heads else 0


def invented_experience(text: str, answer: str, before: Iterable[str] = ()) -> list[str]:
    """写用户自己经历的材料里，替他添的本事、担子、成绩和具体做过的事：成稿里那几小句，原样。"""
    if not _WRITE_UP.search(text) or not _OWN_RECORD.search(text):
        return []
    known = "\n".join((text, *before))
    told, out = _pairs(known), []
    for line in answer[_record_part(answer):].split("\n"):
        bare = _TO_FILL.sub("【】", line)
        if "你" in bare:  # 写自己经历的话里没有「你」：这是说给用户听的
            continue
        for clause in re.split(r"[，。；;！？!?【】]", bare):
            clause = clause.strip(" -*•#\t")
            if any(m[0] not in known for m in _UPGRADE.finditer(clause)):
                out.append(clause)
            elif (listed := _LISTED.search(clause)) and any(
                    len(p := _pairs(x)) and not p & told for x in re.split(r"[、/和及]", listed[1])):
                out.append(listed[0].strip())
    return list(dict.fromkeys(out))[:INVENTED_SHOWN]


def ask_instead(text: str, answer: str, before: Iterable[str] = ()) -> str:
    """改不掉的：那几小句换成问他有没有，不写成他做过的。"""
    before = list(before)
    while extra := invented_experience(text, answer, before):
        at = _record_part(answer)
        changed = answer[at:]
        for clause in extra:
            changed = changed.replace(clause, f"【问：「{clause}」是真的吗？不是就删】", 1)
        if answer[:at] + changed == answer:
            break
        answer = answer[:at] + changed
    return answer


_REWORK = re.compile(r"[^：:\n]{0,24}(?:改[得短长写]|润色|精简|缩短|压[到短缩]|扩写|翻译|译成|换个说法)"
                     r"[^：:\n]{0,24}[：:]\s*\S.{5,}", re.S)


def reworks(text: str) -> bool:
    """原话给在冒号后面、叫它改写或翻译的：回来的就是成稿，不靠模型自己标。"""
    return bool(_REWORK.match(text.strip()))


_PARTICLE = re.compile(r"[的了和是在我你他她它这那就也都]")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]{3,}")


_WRITE_UP = re.compile(r"(?:写|拟|整理|润色|改)[^，。！？\n]{0,14}"
                       r"(?:日报|周报|月报|总结|汇报|纪要|简历|条|信|邮件|通知|回复|稿|文案|说明)")
_CLAUSE = re.compile(r"[^，。；：！？,;:!?\n]+")


def _own_matter(text: str, answer: str, said: str, wrote: str) -> bool:
    """照用户说的事写材料，这一小句换回原词后大半是他的原话：写的就是那件事，插进去的字是添的。"""
    if not _WRITE_UP.search(text):
        return False
    told = _pairs(text)
    lines = [_pairs(re.sub(r"^\s*\d+[.、)）]", "", c.replace(wrote, said))) for c in _CLAUSE.findall(answer) if wrote in c]
    return any(len(p & told) >= SAID_SHARE * len(p) for p in lines if p)


def _whole(wrote: str, rest: str) -> str:
    """插了字的词后面又接了字、合成另一个词的（「需求评审会」+「议」），连那个字一起算。"""
    tail = re.match(r"([\u4e00-\u9fff])(?=[^\u4e00-\u9fff]|[的上中后里前时]|$)", rest)
    return wrote + tail[1] if tail and tail[1] not in "上中后里前时" and wrote[-1] + tail[1] in PHRASES_DICT else wrote


def grafted(text: str, answer: str, before: Iterable[str]) -> list[tuple[str, str]]:
    """用户的词中间被塞进了字（用户说「需求会」，写成了「需求评审会」）：[(用户说的, 写成的)]。
    塞的字在前面别的事里出现过，或者是照他说的事写材料，才算。"""
    if not figures.stands_alone(text):
        return []
    old, out = "\n".join(before), set()
    words = {run[i:i + n] for run in _CJK_RUN.findall(text) for n in (3, 4) for i in range(len(run) - n + 1)}
    for w in words:
        if _PARTICLE.search(w):  # 带「的」「了」的不是一个词
            continue
        for k in range(1, len(w)):
            for m in re.finditer(rf"{w[:k]}([\u4e00-\u9fff]{{2,4}}){w[k:]}", answer):
                wrote = _whole(m[0], answer[m.end():])
                if m[1] not in text and (m[1] + w[k:] in old or _own_matter(text, answer, w, wrote)):
                    out.add((w, wrote))
    return sorted(p for p in out if not any(p != q and q[0] in p[0] for q in out))  # 只留最短的那个说法


def flaws(text: str, answer: str, sums: object = None, before: Iterable[str] = (), mine: str = "") -> str:
    """这份回答哪里不能交：写给模型看的一句，没有毛病是空的。
    sums：它自己列的算式；before：之前对话里的话；mine：助手的人格。"""
    before = list(before)
    out = []
    most, size = most_chars(text), len(_MARKS.sub("", answer))
    if most and size > most:
        out.append(f"用户要 {most} 字以内，这份有 {size} 字，改短到够数")
    about = about_chars(text)
    off = len(re.sub(r"\s", "", answer)) - about
    if about and about <= ABOUT_MAX and abs(off) > about * NEAR:
        out.append(f"用户要 {about} 字左右，这份有 {about + off} 字："
                   + (f"删掉大约 {off} 字，挑要紧的写" if off > 0 else f"再写 {-off} 字"))
    if not _WANTS_BLANK.search(text) and (left := blank(answer)):
        out.append(f"里面留着「{left}」这样的空，用户照抄发出去会闹笑话：换成不用填这一处的说法")
    wrong = [*figures.wrong_sums(sums), figures.wrong_total(answer), figures.misread_clocks(text, answer),
             *arithmetic.wrong(answer)]
    if wrong := [w for w in wrong if w]:
        out.append("数算错了：" + "，".join(wrong) + "。answer 里用到它的地方一起改")
    if old := figures.strays(text, answer, before):
        out.append(f"「{'、'.join(old[:3])}」只在前面聊别的事时出现过：这句是另起的一件，把从那边带来的内容整句拿掉")
    if names := other_names(text, answer, before, mine):
        out.append(f"「{'、'.join(names[:3])}」是前面别的事里的人，和这件没关系：去掉，要署名就用「我」或者不写")
    if mixed := grafted(text, answer, before):
        said, wrote = mixed[0]
        out.append(f"用户说的是「{said}」，你写成了「{wrote}」，多出来的字是从别的事里带来的：照用户的说法写")
    if extra := padded(text, answer):
        out.append(f"「{extra}」用户没说过：他做的事只照他说的写，结果、进展他没说就不写")
    if invented := invented_experience(text, answer, before):
        out.append(INVENTED.format("」「".join(invented)))
    if _follow_up_part(text, answer):
        out.append("他只说了做过的事，没说接下来要做什么：「明日计划」这一节整个去掉，不替他编")
    out += [x for x in (daily_mismatch(answer), near_duplicates(text, answer)) if x]
    if listed := list_check.flaw(text, answer):
        out.append(listed[0])
    if over := over_budget(text, answer):
        out.append(OVER_BUDGET.format(over))
    if silent := limits.silent_over(text, answer):
        out.append(OVER_UNSAID.format("；".join(f"「{x}」" for x in silent)))
    if no_apology(text, answer):
        out.append("这事是用户有错在先：教他发给对方的第一句里就要有明白的道歉（写进引号里那句话，不是只在旁边解释），再说别的")
    if cited := unread_sources(answer, (text, *before)):
        out.append(f"「{cited}」你这次没查过：研究、机构、年份、法条不能凭记忆写成依据，去掉，说成你自己的看法")
    if len(answer) >= ALOUD_FROM and (aloud := thinking_aloud.flaw(answer)):
        out.append(aloud[0])
    if missing := days_missing(text, answer):
        out.append(missing)
    out += health_figures.flaws(text, answer)
    return "；".join(out)


def asked_again(text: str, said: str) -> bool:
    """用户把之前的一件事原样又要了一遍（带的数字也一样；改了条件的不算）。"""
    text, said = _ASIDE.sub("", text), _ASIDE.sub("", said)  # 括号里的补充说明有没有，都是同一件事
    return min(len(_MARKS.sub("", x)) for x in (text, said)) >= AGAIN_FROM and same_request(text, said, AGAIN)
