"""给用户看的字里去掉内部参数：控件编号（e290）、帮手编号（w2）、后台任务编号（game1、video3）、
图片库编号（2026-12-04/ab12….png）、结果编号（#3）、工具名和字段名（video_find、from_cell）、
参数片段（{"capture": …}）、读屏占位说明、整串本机路径（只留文件名）。

模型的想法、步骤名、目标会直接显示在页面、字幕和录像上；那里只留人看得懂的话。
给模型自己的历史不经过这里（编号它还要用）。
"""
from __future__ import annotations

import re

# 内部编号的前缀：控件 e、帮手 w、后台任务（游戏、视频、列表、转文字、切镜头）
ID_PREFIXES = ("e", "w", "game", "video", "list", "speech", "transnet")
_ID = rf"(?<![A-Za-z0-9_])(?:{'|'.join(sorted(ID_PREFIXES, key=len, reverse=True))})\d{{1,5}}(?![A-Za-z0-9_])"
# 括号里只有编号：「苹果（e290）」「(e12、e13)」→ 整个括号去掉
_BRACKET_IDS = re.compile(rf"\s*[（(]\s*(?:编号\s*)?{_ID}(?:\s*[、,，/和]\s*{_ID})*\s*[）)]")
_LABELLED = re.compile(rf"(?:编号\s*|#){_ID}\s*(?:号)?")
_NUMBERED = re.compile(rf"\s*{_ID}\s*号(?![码])\s*")
_BARE = re.compile(rf"\s*({_ID})(?:\s*[、,，和]\s*{_ID})*\s*")
# 图片库编号（带不带日期都算）、结果编号
_CAPTURE = re.compile(r"(?:截图编号\s*)?(?:\d{4}-\d{2}-\d{2}/)?(?<![0-9A-Za-z])[0-9a-f]{16}\.(?:png|jpe?g|webp|gif)")
_RESULT = re.compile(r"(?:存为)?(?:结果\s*)?#\d+")
# 参数片段：{"capture": "…"}、target=e12
_JSON = re.compile(r"\{[^{}]*\"[A-Za-z_]+\"\s*:[^{}]*\}")
# 只认值是内部编号的（target=e12）；网址参数（from=11、p=1）是人看得懂的，不动
_ASSIGN = re.compile(rf"(?<![A-Za-z0-9_?&])[a-z_]+\s*=\s*{_ID}")
# 工具名、字段名：带下划线的英文（video_find、from_cell）；可带反引号
_SNAKE = re.compile(r"(?:(?:先|再)?(?:用|调用|使用|通过)\s*)?`?(?<![A-Za-z0-9])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![A-Za-z0-9])`?")
# 单个英文词的参数名、字段名：说成「task 模式」「look 参数」或加了反引号时才算（「用 app 打开」不动）
_FIELD = re.compile(r"(?:(?:改用|换成|用|走|按)\s*)?(?:`[A-Za-z_]+`|(?<![A-Za-z])[a-z]+(?![A-Za-z])\s*(?=模式|参数|字段|选项))"
                    r"\s*(?:模式|参数|字段|选项)?")
# 整串本机路径：只留文件名
_SEG = r"[^\s/「」『』\"'，。；：、）)]+"
_PATH = re.compile(rf"(?:~|/(?:Users|private|tmp|var|Volumes|home))(?:/{_SEG})*/({_SEG})")
# 读屏占位：「[图片，没写名字：…]」→ 图片；「[图片：苹果]」→ 苹果
_UNNAMED = re.compile(r"\[图片[，,]没写名字[^\]]*\]")
_NAMED = re.compile(r"\[图片[：:]\s*([^\]]+)\]")


_TO_MODEL = re.compile(r"\s*〔提示：[^〕]*〕")


def to_model(advice: str) -> str:
    """失败原因里只写给模型看的那半句（下一步怎么试、怎么跟用户说）：用固定记号括起来，给用户看之前 for_user 会去掉。"""
    return f"〔提示：{advice}〕"


def placeholders(text: str) -> str:
    return _NAMED.sub(r"\1", _UNNAMED.sub("图片", text))


_URL = re.compile(r"(?:https?|file)://[^\s「」『』\"'<>，。；：、）)]+")


def _urls(text: str) -> list[tuple[int, int]]:
    """要原样保留的网址：带协议头的，和没写协议头的（bilibili.com/video/…?from=11）。"""
    from cyber_worker.engine.links import find_links
    spans = [(m.start(), m.end()) for m in _URL.finditer(text)]
    spans += [(a, b) for a, b, _ in find_links(text) if not any(x <= a < y for x, y in spans)]
    return sorted(spans)


def for_user(text: str, strict: bool = True) -> str:
    """网址原样保留（里面的 ?a=1、路径不是内部参数），其余部分去掉内部参数。"""
    if not text:
        return text
    parts, at = [], 0
    for a, b in _urls(text):
        if a < at:
            continue
        parts.append(_clean(text[at:a], strict))
        parts.append(text[a:b])
        at = b
    parts.append(_clean(text[at:], strict))
    out = "".join(parts)
    # 字中间多出来的空格并成一个；行首的缩进是排版（清单里分点再分点），留着
    return re.sub(r"(?<=\S)[ \t]{2,}", " ", out).strip()


def _clean(text: str, strict: bool) -> str:
    """strict：步骤名、想法、目标这类话，光秃秃的编号、带下划线的英文名也去掉；
    回答正文（可能本来就在说型号、代码）只去明显是内部的：括号里 / 标明的编号、图片库编号、参数片段、占位说明。"""
    if not text:
        return text
    t = placeholders(_TO_MODEL.sub("", text))
    t = _CAPTURE.sub("", _JSON.sub("", t))
    t = _NUMBERED.sub("那个", _LABELLED.sub("", _BRACKET_IDS.sub("", t)))
    if strict:
        t = _PATH.sub(r"\1", t)
        t = _ASSIGN.sub("那个", _RESULT.sub("", t))
        t = _SNAKE.sub("", t)
        t = _FIELD.sub("", t)
        t = _BARE.sub(lambda m: _bare(m, t), t)
    if strict:
        t = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", t)  # 去掉东西后中文之间剩的空格
    t = re.sub(r"[（(]\s*[）)]", "", t)  # 里面的东西去掉后剩下的空括号
    return re.sub(r"\s+([，。、；：！？）])", r"\1", t)


def _bare(m: re.Match, t: str) -> str:
    """光秃秃的编号：挨着英文词的（「iPhone e15」）是型号，不动；帮手编号说成「帮手」；
    后台任务说成「后台」；控件编号说成「那个」。"""
    before = t[:m.start()].rstrip()[-1:]
    after = t[m.end():].lstrip()[:1]
    if (before.isascii() and before.isalnum()) or (after.isascii() and after.isalnum()):
        return m.group(0)
    head = m.group(1)
    if head[0] == "w" and head[1:].isdigit():
        return "帮手"
    if head[0] == "e" and head[1:].isdigit():
        return "那个"
    return "后台"


_MOBILE = re.compile(r"(?<![\d.])(1[3-9]\d)([ -]?)\d{4}\2(\d{4})(?!\d)")
_WANTS_PHONE = re.compile(r"电话|手机号|号码|联系方式|怎么联系")


def mask_phones(answer: str, words: str) -> str:
    """回答里的手机号打码（186****2892）：多半是画面上顺带看到的。用户问的就是号码、或者他自己写过的照原样。"""
    if _WANTS_PHONE.search(words):
        return answer
    said = re.sub(r"[ -]", "", words)
    return _MOBILE.sub(lambda m: m.group(0) if re.sub(r"[ -]", "", m.group(0)) in said
                       else f"{m.group(1)}****{m.group(3)}", answer)
