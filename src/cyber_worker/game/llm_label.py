"""真的去问本地模型：给它整屏截图（每种东西框一个、编号）+ 每种东西的行为，让它标：奖励 / 危险 / 空地。"""
import base64
import json
import re
import time

import cv2

from .paths import LLM_MODEL as MODEL
from .paths import LLM_URL as URL

# 通用的类型表：模型按这个标；控制器现在只分三种做法：good = 去拿 / 去；bad = 别进那一格（会动的还要躲远）；none = 当没有
TYPES = [
    ("我的一部分", "bad", "身子、跟着我的东西"),
    ("奖励", "good", "碰到会加分"),
    ("道具", "good", "不加分但会变强：加速、无敌、加命、换武器"),
    ("补给", "good", "回血、加弹药、加时间"),
    ("钥匙", "good", "钥匙或开关：拿到 / 碰到以后能开门、触发机关"),
    ("出口", "good", "出口 / 终点：走到就过关"),
    ("敌人", "bad", "会动、会来伤我"),
    ("子弹", "bad", "飞过来的东西"),
    ("陷阱", "bad", "不动但碰了会受伤：尖刺、岩浆、坑、水"),
    ("预警区", "bad", "先闪一下、过一会儿才变危险的地方"),
    ("障碍", "bad", "墙、石头：不动、挡路，只是不能走进去，可以贴着走"),
    ("边界", "bad", "画面的边：撞了会死、被挡住，或者穿到另一边"),
    ("可破坏的", "bad", "打掉 / 撞掉以后就没了，可能掉东西"),
    ("可推动的", "bad", "箱子之类，能推着走"),
    ("门", "bad", "锁着，要钥匙才能过"),
    ("平台", "none", "平台 / 梯子：横版游戏里能站、能爬的"),
    ("传送门", "none", "进去会从别的地方出来"),
    ("友方", "bad", "队友、路人：别伤他"),
    ("空地", "none", "碰了没事的东西、背景装饰"),
    ("看不出来", "bad", "看不清或拿不准是什么：不要硬猜，选这个"),       # 允许拒答（abstention）：先当危险躲着，等多看几眼或亲身碰过再定
]
ROLE = {n: r for n, r, _ in TYPES}
ROLE["危险"] = "bad"                                   # 旧说法
KIND = {n: n for n, _, _ in TYPES}
KIND["危险"] = "敌人"
TYPE_LINES = "\n".join(f"- {n}：{d}" for n, _, d in TYPES)
TYPE_NAMES = " / ".join(n for n, _, _ in TYPES)

PROMPT = """这是一个游戏的整个窗口截图，包括得分、游戏说明和游戏区域。先看整体：这是什么游戏、规则是什么、怎么得分、怎么会输。
{context}画面里被标成「ME」的是我。游戏区域里每一种东西都框了一个代表，编了号。下面是每种东西的颜色、样子、动不动，以及控制器亲身碰过以后的结果：
{lines}
在这个游戏的规则下，判断每种东西对我来说是哪一种：
""" + TYPE_LINES + """
画面上的分数、血量、时间这些界面不算，不用标。
判断时注意：这个游戏的颜色、形状可能是随便定的，不要只按颜色、形状猜，要看数量、排列、在画面里的位置和整个画面的上下文。
一般来说：数量多、连成一排或一片、不动的，多半是墙 / 障碍；只有一两个、零散分布的，多半是奖励或道具。
只回 JSON，不要解释过程：{{"items": [{{"id": 编号, "role": "上面的一种", "sure": 0到1的把握, "what": "你觉得它是什么，几个字"{harm_field}}}]}}"""
HARM_FIELD = ', "harm": "碰到它会怎样：一碰就死 / 掉血 / 挡路 / 没事"'
# 字幕里说「吃到苹果」「掉进黑洞」「撞上墙」：动词要和这样东西搭得上，所以每样东西各给一个
VERB_FIELD = ', "verb": "我碰到它时说的动词，要和它搭配，两三个字：吃到 / 捡到 / 掉进 / 撞上 / 被打中，拿不准就写 碰到"'
HARMS = ("一碰就死", "掉血", "挡路", "没事")


def ask(frame, things, me_box, timeout=120, extra="", context="", want_harm=False, want_verb=False):
    """things: [(编号, (x0,y0,x1,y1), 行为描述)]。返回 {编号: (role, sure, what)}, 秒数。"""
    img = frame.copy()
    big = max(1, 480 // max(img.shape[:2]))
    img = cv2.resize(img, None, fx=big * 2, fy=big * 2, interpolation=cv2.INTER_NEAREST) if max(img.shape[:2]) < 480 else img
    s = img.shape[1] / frame.shape[1]
    def box(b, col, text):
        x0, y0, x1, y1 = [int(v * s) for v in b]
        cv2.rectangle(img, (x0 - 3, y0 - 3), (x1 + 3, y1 + 3), col, 2)
        cv2.putText(img, text, (x0, max(12, y0 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2)
    box(me_box, (255, 255, 255), "ME")
    for i, b, _ in things:
        box(b, (0, 255, 255), str(i))
    ok, png = cv2.imencode(".png", cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
    lines = "\n".join(f"{i} 号：{d}" for i, _, d in things)
    url = lambda a: "data:image/png;base64," + base64.b64encode(cv2.imencode(".png", cv2.cvtColor(a, cv2.COLOR_RGB2BGR))[1].tobytes()).decode()
    content = [{"type": "text", "text": PROMPT.format(lines=lines, context=context, harm_field=(HARM_FIELD if want_harm else "") + (VERB_FIELD if want_verb else "")) + (("\n补充情况：" + extra) if extra else "")
                + "\n下面先是整个画面（每种东西框出来、标了编号），再是每个编号的放大图。请结合整个画面判断每个编号是什么。"},
               {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png.tobytes()).decode()}}]
    for i, b, _ in things:                       # 局部特写：这一格连同周围一圈，放大到 160 像素，配合整张图看
        x0, y0, x1, y1 = [int(v) for v in b]
        pad = (x1 - x0) // 2
        crop = frame[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad]
        if crop.size:
            crop = cv2.resize(crop, (160, round(160 * crop.shape[0] / crop.shape[1])), interpolation=cv2.INTER_NEAREST)
            content += [{"type": "text", "text": f"{i} 号的放大图（在正中间）："}, {"type": "image_url", "image_url": {"url": url(crop)}}]
    body = {"model": MODEL, "temperature": 0.2, "max_tokens": 1200,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": content}]}
    t = time.time()
    from . import env
    out = env.post(URL, body, timeout)["choices"][0]["message"]["content"]
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S)
    m = re.search(r"\{.*\}", out, re.S)
    res = {}
    items = []
    if m:
        try:
            items = json.loads(m.group(0)).get("items", [])
        except ValueError:                     # 回答不完整（太长被截断）：逐条读出能读的
            for one in re.finditer(r"\{[^{}]*\}", out):
                try:
                    items.append(json.loads(one.group(0)))
                except ValueError:
                    pass
    for it in items:
        if "id" in it and "role" in it:
            one = (ROLE.get(it.get("role"), "bad"), float(it.get("sure", 0.6)), it.get("what", ""), KIND.get(it.get("role"), "障碍"))
            if want_harm:                       # 要伤害程度时多给一项（老的调用方照旧是四项）
                one += (it.get("harm") if it.get("harm") in HARMS else None,)
            if want_verb:                       # 要搭配的动词时再多一项，放最后
                v = str(it.get("verb") or "").strip()
                one += (v if 0 < len(v) <= 4 else "",)
            res[int(it["id"])] = one
    return res, time.time() - t


VERBS_PROMPT = """游戏「{game}」里有这些东西：{names}。
直播字幕要说「我」碰到它们时的那句话，比如「吃到苹果」「掉进黑洞」「撞上墙」「捡到金币」「被子弹打中」。
给每样东西配一个和它搭配得上的动词（两三个字），拿不准就写「碰到」。只回 JSON：{{"名字": "动词", ...}}"""


def verbs_for(game, names, timeout=60):
    """记忆里早就认识、当时没配动词的东西：只问一句文字（不发图），每样东西碰到时怎么说。"""
    from . import env
    body = {"model": MODEL, "temperature": 0.2, "max_tokens": 300, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": VERBS_PROMPT.format(game=game, names="、".join(names))}]}
    out = env.post(URL, body, timeout)["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", out, flags=re.S), re.S)
    try:
        got = json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}
    return {str(k): str(v).strip() for k, v in got.items() if str(k) in names and 0 < len(str(v).strip()) <= 4}
