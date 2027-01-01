"""前面的回答里没有的东西不凭印象补，回原来的文件、网页里看：换了条件重新挑的，
回答里自己承认「之前没提楼层」「表里没写」的。说用户没讲的（「你之前没说预算」）不算，那只有用户知道。"""
from __future__ import annotations

import re
from collections.abc import Iterable

_ADMITS = re.compile(r"(?P<who>你|您)?(?:之前|前面|刚才|刚刚|上面|表里|表格里|文件里|资料里|清单里)[^。！？!?\n，,你您]{0,6}"
                     r"(?:没有?(?:提|写|列|记|标|给出)|没有?(?:这|那)[一]?[项列栏])")

LOOK_BACK = "（要是接着上一件事问的：要用的数据之前的回答里没写全：回到原来的文件、网页里看，别凭印象写）"
_NEW_TERMS = re.compile(r"^(?:那|那么|嗯|哦|好|行)?[，, ]?(?:要是|如果|假如|假设|换成|放宽|不要求|不限|去掉)[^。！？!?\n]{2,40}"
                        r"(?:呢|也行|也可以|也能|都行|怎么选|选哪|哪个|哪几)")
# 「那个月不算的话，平均多少」
_SET_ASIDE = re.compile(r"(?:不算|不计|除外|刨掉|刨去|除掉|除去|去掉|排除)(?:的话|之后|以后|了)?[，, ]"
                        r"|^(?:那|那么)?[，, ]?(?:去掉|除掉|除去|刨去|刨掉|不算|排除)[^，。！？\n]{1,12}[，, ]")
# 「她出半份，重新算」：改了一个条件，整个要照原来的每一笔再来一遍
_REDO = re.compile(r"(?:重新|重|再)(?:算|统计|汇总|分摊|排名?)(?:一?[遍下次])?(?:吧|呢|看看)?[。！!？?]?$")
REDO_MAX = 60    # 比这长的多半自己把数都带齐了
_NUMBER = re.compile(r"\d{2,}(?:\.\d+)?")
_RANKED = re.compile(r"最(?:大|小|多|少|贵|便宜|高|低|长|短|快|慢|轻|重|远|划算|省)"
                     r"|第[一二三四五两\d]+(?:名|高|低|大|小|多|少|贵|便宜|快|慢|远|近)|排(?:第|前)[一二三四五两\d]")
_AT_LARGE = re.compile(r"世界|全球|全国|国内|中国|历史上|人类|地球|宇宙")  # 问的是常识，不是手上这份材料
ASKED_MAX = 24   # 这么短的一句才是就着前面问；长的自己带着条件
PICKED_FROM = 4  # 上一份回答里至少有这么多个数，才像是照着一份材料挑出来的


def picks_again(text: str, said: Iterable[str]) -> bool:
    """换了条件重新挑（「要是没有电梯也行呢」）、排名次（「人最少的是哪个」）：上一份回答多半只写了合格的几个，
    落选的没写全，得回原来的材料里重挑。said：最近几次的回答。"""
    text = text.strip()
    asked = _NEW_TERMS.search(text) or (len(text) <= REDO_MAX and _REDO.search(text)) or (
        len(text) <= ASKED_MAX and (_SET_ASIDE.search(text) or (_RANKED.search(text) and not _AT_LARGE.search(text))))
    return bool(asked) and len(set(_NUMBER.findall("\n".join(said)))) >= PICKED_FROM


def admits(answer: str) -> bool:
    """回答里承认手上的材料缺一样。"""
    return any(not m["who"] for m in _ADMITS.finditer(answer))
