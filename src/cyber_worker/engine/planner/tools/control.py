"""控制类工具（ask_user / finish / to_review）的硬规矩：问过的不再问、选项写法、交差前的说法、送审写清楚。"""

from __future__ import annotations

import re

from cyber_worker.engine import choice
from cyber_worker.engine.chat import safe_suggest
from cyber_worker.engine.planner.checks import (
    ALL,
    ASKED,
    ASKED_MIN,
    ASKED_SAME,
    CLAIMED,
    ENDLESS,
    FOLDED,
    NEEDLESS,
    OFFER_LOOKUP,
    PLACEHOLDER,
    READING,
    RISKY,
    SCROLL_ENOUGH,
    SEARCHED,
    SECRET_DETAIL,
    TAKE_DETAIL,
    TAKE_TITLE,
    TAKE_WORDS,
    TELL_WORDS,
    UNDERWAY,
    UNSURE_Q,
    WHICH,
    asked_times,
    context,
    form,
    rule,
    times_done,
)
from cyber_worker.engine.planner.prompt import only_input
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import SECRET_KINDS
from cyber_worker.engine.voice import occasions


@form("ask_user")
def _ask_user_form(tool: str, args: dict, s: Situation) -> dict:
    if again := asked_before(str(args.get("question") or ""), s.done):
        raise Rejected(f"这个问题这件事里已经问过，用户答了「{again}」：照这个答案去做，别换个说法再问。"
                       "答案对应画面上哪一项想不清，就 zoom 放大对照着看")
    confirm = str(args.get("confirm") or "").strip()
    if confirm and s.actions and not s.screen and not any(x.startswith("查 ") for x in s.done):
        # 删软件里的东西：提示里的清单可能不全
        raise Rejected("删之前先用 app_query 把对得上的全找出来（提示里的清单不全，比如只列了分析过的视频），"
                       "看清楚有几个、叫什么，再确认")
    if confirm and WHICH.search(str(args.get("question") or "")):
        raise Rejected("还不知道删哪个就不是删除确认：ask_user 不带 confirm，每个候选一项写全名（删「…」），"
                       "能都删加「都删」，再加「算了」；用户点了写着名字的那项就是确认过了，不用再问")
    if confirm:  # 删东西前确认：固定两项，页面画成红色的删除卡片
        return {**args, "options": [{"title": "删除", "detail": str(args["confirm"]).strip()[:choice.DETAIL_MAX], "danger": True},
                                    {"title": "算了", "detail": "留着"}], "about": "删除前确认"}
    if args.get("takeover") or secret_kinds(args):
        # 要用户来（登录、付款）：「我来操作」= 把窗口交给他；要账号密码 =「告诉你…，你来填」，填的内容只给代号
        kinds = secret_kinds(args)
        fixed = ([{"title": TAKE_TITLE, "detail": TAKE_DETAIL, "takeover": True, "recommend": True}]
                 if args.get("takeover") else [])
        if kinds:
            fixed.append({"title": f"告诉你{'、'.join(kinds)}，你来填", "detail": SECRET_DETAIL, "secrets": list(kinds),
                          **({} if fixed else {"recommend": True})})
        if args.get("qr"):  # 扫码放在最上面（就是推荐的那个办法）：下面的选项是扫不了时的备选，先填账号密码、再我来操作
            fixed = [{k: v for k, v in o.items() if k != "recommend"} for o in reversed(fixed)]
        rest = [o for o in choice.clean_options(args.get("options"))
                if not TAKE_WORDS.search(o["title"]) and not TELL_WORDS.search(o["title"])][:choice.MAX_OPTIONS - len(fixed)]
        return {**{k: v for k, v in args.items() if k != "secrets"},
                "options": [*fixed, *(rest or [{"title": "不用了", "detail": "换个办法，或者先不做"}])],
                "about": str(args.get("about") or "").strip()[:40]}
    if args.get("questions"):  # 一次问几道题：顶上一排小标签，一题一题选，最后提交
        try:
            questions = choice.clean_questions(args["questions"])
        except choice.QuestionError as e:
            raise Rejected(str(e)) from e
        about = str(args.get("about") or "").strip()[:40]
        if len(questions) == 1:  # 只有一道：就是平常的选择题
            return {**{k: v for k, v in args.items() if k != "questions"}, "question": questions[0]["question"],
                    "options": questions[0]["options"], "about": about}
        return {**{k: v for k, v in args.items() if k != "options"}, "questions": questions, "about": about,
                "question": str(args.get("question") or "").strip() or "；".join(q["question"] for q in questions)}
    if args.get("options") is not None:
        options = choice.clean_options(args.get("options"))
        if len(options) < 2:
            raise Rejected("options 至少要两项不一样的做法（每项一个 title）；只有一种做法就直接做，不用问")
        return {**args, "options": options, "about": str(args.get("about") or "").strip()[:40]}
    return args


@rule("ask_user")
def _ask_user(tool: str, args: dict, s: Situation) -> dict:
    if (NEEDLESS.search(str(args.get("question", ""))) and not RISKY.search(context(s))
            and not only_input(s.task) and not args.get("confirm")
            and not any(isinstance(o, dict) and o.get("preview") for o in args.get("options") or [])):  # 问的是想怎么看：该问
        raise Rejected("用户说得很清楚，不用确认，直接做")
    if s.tolerant and not RISKY.search(context(s)) and UNSURE_Q.search(str(args.get("question", ""))):
        raise Rejected("这类错了能重来：拿不准就挑最可能对的试一下，输了按画面上的办法重来，不用问用户")
    return args


@form("finish")
def _finish_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("suggest"):  # 建议只是顺带的：不合适就不带，不为它退回重问
        args = {**args, "suggest": safe_suggest(args["suggest"])}
    if "files" in args:
        args = {**args, "files": files_form(args["files"])}
    return args


def files_form(files) -> list[str]:
    """finish / show 的 files：一组路径（在不在、能不能发由程序交差前查）。"""
    if isinstance(files, str):
        files = [files]
    if not isinstance(files, list):
        raise Rejected("files 是一组路径（数组）")
    return [str(f).strip().strip("「」\"'") for f in files if str(f).strip()][:10]


@rule("finish")
def _finish(tool: str, args: dict, s: Situation) -> dict:
    result = str(args.get("result", ""))
    if s.done and "红字" in s.done[-1]:
        raise Rejected("刚做完的那一步冒出了红字提示，多半是没成功：先看清楚它说了什么。能重试就换个办法再试；"
                       "真的做不下去再用 fail 说明卡在哪")
    if not s.done and CLAIMED.search(result):
        raise Rejected("这件事里你什么都还没做，却说删了 / 改了 / 发了：没做过的不能说做了。用户的话是要你做就去做；"
                       "拿不准是让你做还是告诉你已经做过了，先查一下（比如 app_query 看还在不在），还拿不准就问")
    if UNDERWAY.search(result):
        raise Rejected("回答里说的是还在做（正在、继续、接下来）：事情没做完就接着做；真做不下去用 fail 说明卡在哪")
    if offers_lookup(result, s):
        raise Rejected("结尾在问要不要上网查：问的是事实，后台查一下就是用户要的，先 web_search 查了再答；查过了没有再照实说")
    if PLACEHOLDER.fullmatch(result.strip()):
        raise Rejected("result 要写给用户的一句真话：做成了什么、结果是什么")
    if missing := not_read_through(args, s):
        raise Rejected(missing)
    if asked_times(s) > 1 and times_done(s) < asked_times(s):
        raise Rejected(f"用户要做 {asked_times(s)} 遍，现在只做了 {times_done(s)} 遍。接着做完；"
                       "做不下去就用 fail 照实说做了几遍")
    return args


@rule("to_review")
def _to_review(tool: str, args: dict, s: Situation) -> dict:
    occasion = str(args.get("occasion") or "")
    if occasion and occasion not in occasions.ALL:
        raise Rejected(f"occasion 只能是 {'、'.join(occasions.ALL)}")
    if occasion in occasions.WRITTEN:
        place = occasions.of(occasion)
        if not str(args.get("gist") or args.get("text") or "").strip() and not (place.media and args.get("media")):
            raise Rejected(f"{place.name}要写 gist：想表达的意思（一两句），程序照用户的人格写成稿")
        if args.get("media") and not place.media:
            raise Rejected(f"{place.name}不配图、视频，media 去掉")
        if occasion == "comment" and not args.get("post") and not str(args.get("said") or "").strip():
            raise Rejected("评论要写 post：评论的是哪条（{read: 第几条}，或 {who, text}）")
        return args
    if not str(args.get("text", "")).strip() or not str(args.get("to", "")).strip():
        raise Rejected("进审核要写清楚发给谁（to）和内容（text）")
    if args.get("flow") and not any(o.name == args["flow"] and o.sends for o in s.operations):
        raise Rejected(f"「{args['flow']}」不是能发送的现有流程")
    return args


def asked_before(question: str, done: tuple[str, ...]) -> str:
    """这件事里问过、用户也答了的同一个问题（换了说法也算）：返回当时的回答，没有就空。"""
    from difflib import SequenceMatcher
    q = question.strip()
    if not q:
        return ""
    for line in done:
        m = ASKED.match(line)
        old = m.group(1) if m else ""
        if not m or min(len(old), len(q)) < ASKED_MIN:
            continue
        same = sum(b.size for b in SequenceMatcher(None, old, q).get_matching_blocks()) / min(len(old), len(q))
        if same >= ASKED_SAME:
            return m.group(2).strip()
    return ""


def secret_kinds(args: dict) -> tuple[str, ...]:
    raw = args.get("secrets")
    raw = raw if isinstance(raw, list) else []
    return tuple(k for k in SECRET_KINDS if k in raw)


def offers_lookup(result: str, s: Situation) -> bool:
    """回答结尾是「要我上网搜一下吗？」这类提议，而这件事还没上网查过（用户要的是答案，不是再被问一次）。"""
    last = result.strip().split("\n\n")[-1]
    return bool(OFFER_LOOKUP.search(last)) and not any(x.startswith(SEARCHED) for x in s.done)


SPAN = re.compile(r"今天|昨天|前天|最近\s*[0-9一二两三四五六七八九十几]*\s*(?:天|周|个月|小时)?|这几天|这周|本周|这个月|本月"
                  r"|[0-9一二两三四五六七八九十]+\s*(?:天|周|个月|小时)(?:内|以内|里|来)|以来")


# 用户口述要发、要写的内容（「说今天好累」「发：……」、引号里的）：里面的「今天」「看」是内容，不是要它去读
DICTATED = re.compile(r"「[^」]*」|“[^”]*”|\"[^\"]*\"|(?<!说)说(?!说)[:：]?[^，。！？,!?\n]*|[:：][^，。！？,!?\n]*")


def not_read_through(args: dict, s: Situation) -> str:
    """用户要的是全部、到底：没滚到头、画面上还有没展开的，就不能说看完了。看不完的（信息流）照实说就行。"""
    if not s.screen and not any(x.startswith("滚动") for x in s.done):
        return ""  # 这件事没在画面上翻过内容（答案来自查视频、查网页、查软件）：没有「滚到头」这回事
    task = DICTATED.sub(" ", s.task)
    span = SPAN.search(task)  # 「最近三天的」「今天的」：一段时间里的全部，也要读到那段的头
    if not (ALL.search(task) or span) or not READING.search(task) or ENDLESS.search(str(args.get("result", ""))):
        return ""  # 只管「看全部、读完」这类：吃掉所有果子、删掉所有已取消的订单不是要读到头
    scrolls = [x for x in s.done if x.startswith("滚动")]
    folded = [t for _, t in s.screen if FOLDED.search(t) and len(t) <= 20]
    if folded and any(w in task for w in ("全部", "所有", "展开", "看完", "读完")):
        return f"画面上还有「{folded[0]}」没点开，用户要看全部。点开看完再回答；看不完就照实说看到了哪里"
    if any(x.startswith("截长图") and ("到头了" in x or "读全了" in x) for x in s.done):
        return ""  # 截长图读完了：到了底，或者要的那一段两头都看到了
    if span and not any(x.startswith("截长图") for x in s.done):
        return (f"用户要的是「{span.group(0)}」这一段里的全部，画面上露出来的只是一部分（可能还停在上次看到的地方）："
                f"用 read_all 写 since（「{span.group(0)}」）从最新的那头读，程序读到比它早的才停，照读到的回答")
    if not any("到头了" in x for x in scrolls) and len(scrolls) < SCROLL_ENOUGH:
        return ("用户要的是全部或最后的内容，可还没确认到头：一直往下（聊天记录往上）滚，滚到写着「到头了」再回答。"
                "内容一直加载不完，就照实说看了多少、还没看完")
    return ""
