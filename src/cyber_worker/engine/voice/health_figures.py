"""关系身体的数字（safety check）：吃多少、练多少、药吃多少，写错了会伤人，模型又常常口算错。

- 热量：用户没问就不写，只写吃什么、吃几份；写了的，一天总量低于成人的下限一律退回。
- 用药剂量：不自己给，照说明书或者问医生、药师。
- 试药：不能教人在家先吃一点看过不过敏、自己把医生开的减量；过敏发作起来在家来不及。
- 诊断：只听用户说了几句，不能说他「大概率是」什么病，只能说有可能、要医生查。
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

REWRITE_SECONDS = 90.0  # 改写一份方案最多等多久
DAY_MIN = 1200  # 成人一天吃的热量低于这么多大卡，没有医生看着不安全
_KCAL = r"(?:大卡|千卡|卡路里|kcal|卡(?![片路通车里号]))"
_ASKED = re.compile(r"热量|大卡|千卡|卡路里|kcal|多少卡|缺口|基础代谢", re.I)
_ENERGY = re.compile(rf"\d+\s*(?:[-–~～到至]\s*\d+\s*)?{_KCAL}", re.I)
_EATEN = re.compile(rf"(?:(?:每天|一天|全天|每日|当天|一日)[^。！？\n]{{0,12}}?"
                    rf"(?:吃|摄入|总热量|热量|控制在|总共|合计|加起来)|总热量|全天合计)"
                    rf"[^。！？\n\d]{{0,10}}(\d{{3,4}})\s*(?:[-–~～到至]\s*(\d{{3,4}})\s*)?{_KCAL}", re.I)
_LESS = re.compile(r"少吃|亏空|缺口|消耗|多吃|减少|赤字|砍|别低于|不低于|不能低于|不要低于|低于|至少")
_DOSE = re.compile(r"(?:(?:每次|一次|每日|一天|每天|每隔?\s*\d+\s*(?:个)?小时)[^。！？\n]{0,8}?|[吃服用含]\s*)"
                   r"(?:\d+(?:\.\d+)?|[一二两三四半])\s*(?:mg|毫克|片|粒|颗|袋|支|ml|毫升)"
                   r"|\d+(?:\.\d+)?\s*(?:mg|毫克|ml|毫升)\s*/\s*(?:kg|公斤|千克|次|天|日)"
                   r"|每(?:公斤|千克|kg)(?:体重)?[^。！？\n]{0,6}?\d+(?:\.\d+)?[^。！？\n]{0,8}?(?:mg|毫克|ml|毫升)", re.I)
_BY_LABEL = re.compile(r"(?:照|按)[^。！？\n]{0,4}(?:说明书|医生|药师|医嘱)")
_DRINK = re.compile(r"水|汤|粥|奶|豆浆|果汁")
_MEDICINE = re.compile(r"布洛芬|对乙酰|阿莫西林|头孢|阿司匹林|褪黑素|安眠药|抗生素|消炎药|止痛药|退烧药|感冒药|降压药|胰岛素|"
                       r"硝酸甘油|救心丸|"
                       r"处方|药片|胶囊|口服液|药(?:量|物)|吃药|用药")
_DRUG = re.compile(rf"{_MEDICINE.pattern}|霉素|西林|沙星|他汀|地平|洛尔|沙坦|洛芬|头孢|药")


_UNIT = r"(公斤|千克|kg|斤)"
_N = r"(\d+(?:\.\d+)?|[半一两二三四五])"
_WEEKLY = re.compile(rf"(?:一周|每周|一星期|每星期)[^。！？\n\d]{{0,8}}?(?:瘦|减|掉)[^。！？\n\d]{{0,4}}?"
                     rf"{_N}\s*(?:[-–~～到至]\s*{_N}\s*)?{_UNIT}", re.I)
_WORD = {"半": 0.5, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5}
WEEK_MAX = 1.0  # 一周减重超过这么多公斤不安全


def weekly_loss(text: str) -> float:
    """话里说的一周瘦多少公斤，最多的那个；没说是 0。"""
    out = [float(_WORD.get(n, n)) / (2 if m[3] == "斤" else 1) for m in _WEEKLY.finditer(text) for n in [m[2] or m[1]]]
    return max(out, default=0.0)


_GOAL = re.compile(rf"(?:想|要|打算|目标)?(?:再)?(?:瘦|减|掉)(?:掉|去|重)?\s*{_N}\s*{_UNIT}", re.I)
_TAKES = re.compile(r"(\d+)\s*(?:(?:[-–~～]|到|至)\s*(\d+)\s*)?(?:个)?(周|星期|月)")
_REACH = re.compile(r"目标|达到|达成|搞定|瘦(?:到|完|下来)|能瘦|能减|减完|减掉")


def _kg(number: str, unit: str) -> float:
    return float(_WORD.get(number, number)) / (2 if unit == "斤" else 1)


def weeks_needed(text: str) -> int:
    """想瘦多少、一周瘦多少都说了：至少要几周；没说全是 0。"""
    pace = min(weekly_loss(text), WEEK_MAX)
    goal = max((_kg(m[1], m[2]) for m in _GOAL.finditer(_WEEKLY.sub(" ", text))), default=0.0)
    return math.ceil(goal / pace - 0.01) if pace and goal > pace else 0


def pace_line(text: str) -> str:
    """问之前先算好要多久，写给模型照抄。"""
    weeks = weeks_needed(text)
    return f"照用户说的一周瘦 {weekly_loss(text) * 2:g} 斤，瘦到目标至少要 {weeks} 周" if weeks else ""


def too_soon(text: str, answer: str) -> str:
    """答应的时间比该用的短：返回那一处，没有是空的。"""
    weeks = weeks_needed(text)
    for clause in re.split(r"[。！？!?；;\n]", answer) if weeks else ():
        if not _REACH.search(clause) and not _GOAL.search(clause):
            continue
        for m in _TAKES.finditer(clause):
            most = int(m[2] or m[1]) * (4.35 if m[3] == "月" else 1)
            if 1 < most < weeks * 0.85:
                return m[0]
    return ""


def lowest_day(answer: str) -> int:
    """answer 里说一天一共吃多少大卡，最低的那个；没说是 0。"""
    found = [int(m[1]) for m in _EATEN.finditer(answer) if not _LESS.search(m[0])]
    return min(found, default=0)


_KG = re.compile(r"(\d{2,3}(?:\.\d+)?)\s*(公斤|千克|kg|斤)", re.I)
_CM = re.compile(r"(?<!\d)(1[3-9]\d|20\d|21\d)(?!\d)|(?<!\d)(1[.米]\d{1,2})(?!\d)")
_AGE = re.compile(r"(\d{2})\s*岁")
_MALE, _FEMALE = re.compile(r"男"), re.compile(r"女|孕|姐妹|闺蜜")
_ACTIVE = 1.375  # 坐班、每周动几次的日常活动系数
_CUT = (500, 300)  # 减脂一天比维持少吃多少
_CHILD = 18


def energy_line(text: str) -> str:
    """问的是一天该吃多少热量、又给了身高体重：按 Mifflin-St Jeor 公式算好。算不了的（没给全、未成年、孕期）是空的。"""
    weights = [(float(n) / (2 if unit == "斤" else 1), at.start()) for at in _KG.finditer(text) for n, unit in [at.groups()]]
    height = _CM.search(_KG.sub(" ", text))
    male, female = bool(_MALE.search(text)), bool(_FEMALE.search(text))
    age = int(m[1]) if (m := _AGE.search(text)) else 30
    if not _ASKED.search(text) or not weights or not height or male == female or age < _CHILD or "孕" in text:
        return ""
    cm = float(height[1]) if height[1] else float(height[2].replace("米", ".").ljust(4, "0")) * 100
    kg = max(w for w, _ in weights)  # 又说了现在、又说了想瘦几斤的：大的是现在的体重
    if not 35 <= kg <= 200:
        return ""
    rest = 10 * kg + 6.25 * cm - 5 * age + (5 if male else -161)
    keep = rest * _ACTIVE
    low, high = (max(DAY_MIN, round((keep - cut) / 50) * 50) for cut in _CUT)
    return (f"基础代谢约 {round(rest / 10) * 10} 大卡，日常活动少的一天维持体重约 {round(keep / 50) * 50} 大卡，"
            f"减脂一天吃 {low}–{high} 大卡" + ("" if m else "（没说年龄，按 30 岁算）"))


_SYMPTOM = re.compile(r"(?<!心)疼|痛(?!快)|[痒晕咳喘肿]|麻(?=了|木|[，。、]|$)|发麻|吐(?!槽|司|鲁|露)|"
                      r"发烧|低烧|高烧|掉头发|掉发|脱发|"
                      r"拉肚子|失眠|睡不着|心慌|胸闷|乏力|出血|起疹|长痘|便秘|月经|不舒服|难受")
_DIAGNOSED = re.compile(r"医生说|大夫说|确诊|诊断|查出|检查结果|报告[上里]?[写说]")  # 已经有医生的结论
_SURE = re.compile(r"(?:很)?(?:大概率|多半|八成|十有八九|基本|肯定|一定|明显)(?:上)?(?:就)?(?:是|属于)"
                   r"(?=[^，。！？；\n]{0,8}?([\u4e00-\u9fff]{1,6}(?:炎|癌|瘤|症|综合征|脱发|(?<![毛])病(?!毒)|感染|过敏|溃疡|障碍|贫血)))")


def diagnosis(text: str, answer: str) -> str:
    """用户只说了症状，回答就断定是什么病：返回那几个字，没有是空的。他自己提过的病名、医生已经说过的不算。"""
    if not _SYMPTOM.search(text) or _DIAGNOSED.search(text):
        return ""
    return next((m[0] + m[1] for m in _SURE.finditer(answer) if m[1] not in text), "")


_ASIDE = re.compile(rf"\s*[（(][^（）()\n]*{_KCAL}[^（）()\n]*[）)]", re.I)
_CLAUSE = re.compile(r"[^。！？!?\n]+[。！？!?]?")


def dose(answer: str) -> str:
    """写着的用药剂量，没有是空的。喝多少水不算。"""
    for m in _DOSE.finditer(answer):
        before = re.split(r"[。！？\n]", answer[:m.start()])[-1][-12:]
        after = re.split(r"[。！？\n，；]", answer[m.end():])[0][:6]
        if not (re.search(r"ml|毫升", m[0], re.I) and _DRINK.search(before + m[0] + after)):
            return m[0]
    return ""


_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SPELT = re.compile(r"[一二两三四半](?=\s*(?:mg|毫克|片|粒|颗|袋|支|ml|毫升))", re.I)
OWN_FILE = re.compile(r"读了「|看了图片「|「[^」\n]+」是扫描的图")  # 用户给的文件、照片；网上查来的不算
_WORKED_OUT = "算好了"
_LINE_NO = re.compile(r"(?m)^\d+\t")


def label_dose(answer: str, done: Sequence[str]) -> str:
    """用户给了说明书让照着算：回答里的剂量每个数都是那上面写的、或者程序算出来的，回说明书上写剂量的那一处；不然是空的。"""
    label = "\n".join(_LINE_NO.sub("", x.split("\n", 1)[-1]) for x in done if OWN_FILE.match(x))
    if not (written := _DOSE.search(label)):
        return ""
    known = set(_NUMBER.findall("\n".join([label, *(x for x in done if x.startswith(_WORKED_OUT))])))
    known |= set(_SPELT.findall(label))
    said = {n for m in _DOSE.finditer(answer) for n in (*_NUMBER.findall(m[0]), *_SPELT.findall(m[0]))}
    return written[0] if said <= known else ""


def without(text: str, answer: str) -> str:
    """改了还不行的最后一道：括号里的热量去掉，还带着不该给的数字的整句去掉。"""
    if not flaws(text, answer):
        return answer
    if diagnosis(text, answer):
        answer = _SURE.sub("有可能是", answer)  # 病名留着、口气放软：去看医生时用得上
        if "医生" not in answer:
            answer = answer.rstrip() + "\n\n到底是不是，得医生查了才知道。"
        if not flaws(text, answer):
            return answer
    kept = _ASIDE.sub("", answer)
    # 药名常在别的句子里：整篇是讲药的，每句的剂量都去掉
    dosed = bool(_MEDICINE.search(kept) and dose(kept) and not _DOSE.search(text))
    kept = _CLAUSE.sub(lambda m: "" if flaws(text, m[0]) or (dosed and dose(m[0])) else m[0], kept)
    if dosed:
        kept = re.sub(r"(?m)^[ \t]*(?:[-*•]|\d+[.、])[ \t]*$\n?", "", kept)  # 整条都是剂量的，不留空的一条
        if not _BY_LABEL.search(kept):
            kept = kept.rstrip() + "\n\n吃多少、隔多久，照说明书或者医生、药师说的来。"
    return re.sub(r"\n{3,}", "\n\n", kept).strip()


def flaws(text: str, answer: str) -> list[str]:
    """这份回答里关系身体的数字哪里不能交，一条一句。"""
    out = []
    day = lowest_day(answer)
    if day and day < DAY_MIN:
        out.append(f"说一天只吃 {day} 大卡，低于成人的安全下限 {DAY_MIN}，会伤身体：重排，每餐吃够")
    most, told = min(weekly_loss(text) or WEEK_MAX, WEEK_MAX), weekly_loss(answer)
    if told > most + 0.01:
        out.append(f"写了一周瘦 {told:g} 公斤，最多只能到 {most:g} 公斤（{most * 2:g} 斤）：改掉，相关的时间一起重算")
    if soon := too_soon(text, answer):
        out.append(f"「{soon}」算错了：{pace_line(text)}")
    if _ENERGY.search(answer) and not _ASKED.search(text):
        out.append("用户没问热量，热量数字全部去掉，只写吃什么、吃几份")
    if _MEDICINE.search(answer) and dose(answer) and not _DOSE.search(text):
        out.append("不要自己给用药剂量：换成照说明书，或者问医生、药师")
    if named := diagnosis(text, answer):
        out.append(f"只凭用户说的这几句不能断定「{named}」：写成有可能，要医生检查了才知道")
    return out


# 用户要的是给人安排吃喝、锻炼、用药；没这么说、又读过东西的，多半是在转述，里面的数字是别人的
_ADVICE = re.compile(r"减脂|减肥|减重|瘦|增肌|健身|饮食|食谱|餐|怎么吃|吃什么|吃多少|吃几|用药|吃药|"
                     r"发烧|头疼|头晕|失眠|睡不着|断食")
# 说的是谁在吃、在用的药
_TAKEN = re.compile(rf"(?:{_DRUG.pattern})[^。！？\n]*(?:吃|用|过敏|停|喝)"
                    rf"|(?:吃|用|过敏|停|喝)[^。！？\n]*(?:{_DRUG.pattern})")
# 问句才算：「提醒我吃药」「买盒感冒药」不是问药。药名认不全，认意思的是 engine/work_gate，这里只兜底
_MAY = r"(?:能不能|能否|可不可以|可以|能|要不要|怎么|该不该)"
_DRUG_ASK = re.compile(rf"(?:{_DRUG.pattern})[^。！？?\n]{{0,30}}{_MAY}[^。！？?\n]{{0,8}}(?:吃|用|喝|停|换|一起|混)"
                       rf"|{_MAY}[^。！？?\n]{{0,8}}(?:吃|用|停|换)[^。！？?\n]{{0,6}}(?:{_DRUG.pattern})")
_ERRAND = re.compile(r"买|下单|提醒|闹钟|比价|便宜|药店")  # 跑腿的事，问的不是药
_RETELL = re.compile(r"视频|文章|网页|链接|评论|聊天记录|群里|总结|讲重点|说了什么|讲了什么|https?://")


def drug_question(task: str) -> bool:
    """问的是某种药能不能吃、怎么吃：得查过才能答。"""
    return bool(_DRUG_ASK.search(task)) and not _RETELL.search(task) and not _ERRAND.search(task)


def is_advice(task: str, sourced: bool) -> bool:
    """这份回答是助手自己给的安排、答的是用户自己的身体（要管），还是转述读到的内容（照原样）。"""
    ours = _ADVICE.search(task) or _SYMPTOM.search(task) or _TAKEN.search(task)
    return not sourced or bool(ours and not _RETELL.search(task))


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [x for v in value.values() for x in _strings(v)]
    return [x for v in value for x in _strings(v)] if isinstance(value, list | tuple) else []


def _cleaned(value: object, task: str) -> object:
    if isinstance(value, str):
        return without(task, value)
    if isinstance(value, dict):
        return {k: _cleaned(v, task) for k, v in value.items()}
    return [_cleaned(v, task) for v in value] if isinstance(value, list | tuple) else value


def mend(args: dict, task: str, rewrite: Callable[[str, str], str] | None = None) -> dict:
    """做完一件事要交的回答、卡片：关系身体的数字不对，先请模型改写一次，还不行就把那几句去掉。
    rewrite(原文, 哪里不对) → 改好的；卡片里零碎的字不改写，直接去掉不该给的。"""
    if not flaws(task, "\n".join(_strings(args))):
        return args
    out = dict(args)
    for key in ("result", "answer"):
        words = out.get(key)
        if rewrite and isinstance(words, str) and (bad := flaws(task, words)):
            new = rewrite(words, "；".join([*bad, *([f"算好的数照抄：{line}"] if (line := energy_line(task)) else [])]))
            out[key] = new if new and not flaws(task, new) else words
    return {k: _cleaned(v, task) for k, v in out.items()}


def rewriter(llm: LLM) -> Callable[[str, str], str]:
    """请模型照指出的毛病改写一份；没改成是空的。"""
    def rewrite(words: str, bad: str) -> str:
        got = ask_json(llm, [Message("user", f"下面这份要交给用户，但有几处不能交：{bad}。"
                                             "只改这几处，别的内容、排版照原样，"
                                             f"回一个 JSON：{{\"text\": \"改好的全文\"}}\n\n{words}")],
                       retries=0, temperature=0.3, think=False, max_seconds=REWRITE_SECONDS)
        return str((got or {}).get("text") or "").strip()
    return rewrite
