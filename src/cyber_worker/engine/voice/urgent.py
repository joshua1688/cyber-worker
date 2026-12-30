"""急症红旗征象（red-flag triage）：用户说的是自己或身边人正在发生、耽误不起的情况，先让他打 120，再谈别的。

字面像急症的（signs）马上问模型一句：是不是真的正在发生（笑得喘不上气、写小说、说去年的事都不是）；几秒内没问到，
就当是真的提醒。查资料要几分钟，急症等不了。只提醒去急救，不说是什么病。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message

WAIT = 6.0  # 最多等模型几秒（连排队一起算）
HEAD = 160  # 交的回答开头这么多字里要有 120

_CHEST = re.compile(r"(?:胸口|胸部|胸前|前胸|心口|胸)[^，。；！？\n]{0,6}?(?:压着疼|压着痛|剧痛|闷痛|疼|痛|闷|压|紧|憋)")
_LENGTH = re.compile(r"分钟|小时")  # 持续多久：用来判断，不当症状念出来
_WITH_CHEST = re.compile(r"(?:胳膊|手臂|肩膀|后背|下巴|左肩|左手)[^，。；！？\n]{0,5}(?:麻|疼|痛|酸)|冷汗|大汗|喘不[上过]|"
                         r"呼吸困难|透不过气|想吐|恶心|(?:十几|几十|半|[二三四五六七八九]?十[一二三四五六七八九]?|\d+)\s*(?:个)?(?:多)?(?:分钟|小时)")
_ALONE = re.compile(
    r"(?:半边|一侧|单侧|左半|右半|一边)[^，。；！？\n]{0,6}(?:麻|没力|无力|没劲|动不了|没知觉)|(?:嘴|口角|嘴角)[^，。；！？\n]{0,2}歪|"
    r"(?:突然|忽然)[^，。；！？\n]{0,6}(?:说话不清|说不清话|说不出话|看不见)|口齿不清|"
    r"呼吸困难|喘不[上过]来?气|透不过气|嘴唇(?:发紫|发青)|叫不醒|昏迷|昏过去|没有?意识|失去意识|抽搐|"
    r"大出血|血?止不住血?|吐血|呕血|喉咙肿[^。！？\n]{0,8}喘")
ASK = """有人对助手说了下面这句话。判断：是不是他自己或他身边的人，此刻身体真的正出现危险的症状，要马上急救？
打比方、夸张、说笑，写故事、讲剧情、转述新闻，说的是已经过去的事，问一般的医学知识，都不是。拿不准算是。
只回一个 JSON 对象：{{"now": true 或 false}}

这句话：{text}"""
_NOT_NOW = re.compile(r"笑[得到死]|累得|气得|吓得|卷得|忙得|"
                      r"以前|去年|前年|上次|小时候|当年|小说|电影|电视剧|剧情|梦见|梦到|视频里|新闻|文章|"
                      r"(?:有|是|会有)(?:什么|哪些)(?:症状|表现|征兆|前兆)|怎么预防|什么意思|科普")
_NEGATED = re.compile(r"(?:没有?|不|无|并未|未)(?:再|会|觉得|感觉)?$")


def signs(text: str) -> list[str]:
    """话里哪几样字面上是耽误不起的，照原话；没有是空的。写着「没有」的不算。是不是真在发生由 happening 判断。"""

    def told(pattern: re.Pattern) -> list[str]:
        return [m[0] for m in pattern.finditer(text) if not _NEGATED.search(text[:m.start()])]

    chest = told(_CHEST)
    beside = told(_WITH_CHEST) if chest else []
    beside_told = [x for x in beside if not _LENGTH.search(x)]
    found = [*(chest[:1] + beside_told if beside else []), *told(_ALONE)]
    return list(dict.fromkeys(found))[:3]


def happening(llm: LLM | None, text: str) -> bool:
    """按意思判断是不是真的正在发生；没有模型、问不到时，除非字面上就写着是以前的事、故事、问知识，都当真的。"""
    if llm is not None:
        pool = ThreadPoolExecutor(1, thread_name_prefix="urgent")
        try:
            raw = pool.submit(ask_json, llm, [Message("user", ASK.format(text=text))], retries=0, temperature=0,
                              think=False, max_seconds=WAIT).result(WAIT)
            if raw and isinstance(raw.get("now"), bool):
                return raw["now"]
        except (Late, LLMTooLong, LLMUnavailable, LLMError):
            pass  # 问不到、来不及：照字面
        finally:
            pool.shutdown(wait=False)
    return not _NOT_NOW.search(text)


def first_words(text: str, real: Callable[[str], bool] | None = None) -> str:
    """马上说的那句；不是急症是空的。real：按意思判断是不是真在发生（happening）。"""
    found = signs(text)
    if not found or not (real or (lambda t: happening(None, t)))(text):
        return ""
    return (f"先别等我查，现在就打 120：你说的「{'」「'.join(found)}」可能很急，耽误不起。"
            "坐着或躺着别乱动，叫身边的人陪着，别自己开车去。你先打电话，剩下的我接着弄。")


def missing(answer: str) -> str:
    """已经认定是急症，回答开头却没说打 120：返回要模型改的话。"""
    if "120" not in answer[:HEAD]:
        return "用户说的情况可能是急症：回答第一句就写现在打 120、别自己去，后面才是别的，越短越好"
    return ""
