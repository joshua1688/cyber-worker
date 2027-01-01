"""控制类工具（ask_user / finish / to_review）的硬规矩：问过的不再问、选项写法、交差前的说法、送审写清楚。"""

from __future__ import annotations

import re
from collections.abc import Sequence

from cyber_worker.engine import choice
from cyber_worker.engine import form as input_form
from cyber_worker.engine.planner import app_first, blocks, draft_edits
from cyber_worker.engine.planner.checks import (
    ASKED,
    ASKED_MIN,
    ASKED_SAME,
    ENDLESS,
    FOLDED,
    LISTED,
    NEEDLESS,
    NOT_RECORDED,
    NOT_SAVED,
    NOT_TOLD,
    OFFER_LOOKUP,
    PLACEHOLDER,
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
    about_to,
    asked_times,
    both_ends,
    claims_change,
    claims_recorded,
    claims_saved,
    context,
    form,
    promised_only,
    rule,
    times_done,
)
from cyber_worker.engine.planner.prompt import only_input
from cyber_worker.engine.planner.reading_scope import span_of, wants_all
from cyber_worker.engine.planner.situation import NotReadThrough, Rejected, Situation
from cyber_worker.engine.planner.tools import SECRET_KINDS
from cyber_worker.engine.planner.tools.screen import red_alert
from cyber_worker.engine.voice import occasions, platforms


@form("ask_user")
def _ask_user_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("question") or "").strip() and not args.get("questions"):
        raise Rejected("ask_user 要写 question：问用户的那句话。要先点画面上的东西就单独用 click")
    if again := asked_before(str(args.get("question") or ""), s.done):
        raise Rejected(f"这个问题这件事里已经问过，用户答了「{again}」：照这个答案去做，别换个说法再问。"
                       "答案对应画面上哪一项想不清，就 zoom 放大对照着看")
    if args.get("fields"):
        return _with_fields(args)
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
        if way := unopened_scan(args, s):
            raise Rejected(f"登录先用扫码：画面上有「{way}」，先点开它找二维码，"
                           "找到了 ask_user 带 qr: true；点开没有再问别的登录方式")
        given = choice.clean_options(args.get("options"))
        ways = [kinds] if kinds else []
        if kinds and "密码" not in kinds and any("密码" in o["title"] for o in given):  # 短信登录之外还能用密码：排在它后面
            ways.append(("账号", "密码"))
        # 按方便程度排：扫码（放在最上面的图）→ 短信验证码 → 账号密码 → 我来操作。有码时不标推荐，码就是推荐的
        fixed: list[dict] = [{"title": f"告诉你{'、'.join(way)}，你来填", "detail": SECRET_DETAIL, "secrets": list(way)}
                             for way in ways]
        # 这一页应用不让截屏（登录页常见）：码截不出来，画面交给用户也是黑的，请他在设备上弄，再多给一个方向（网页版）
        blocked = HIDDEN_MARK in s.screen_note and (bool(kinds) or "登录" in str(args.get("question") or ""))
        if args.get("takeover"):
            fixed.append({"title": ON_DEVICE, "detail": "登好了再点这一项，接着往下做"} if blocked
                         else {"title": TAKE_TITLE, "detail": TAKE_DETAIL, "takeover": True})
        if fixed and not args.get("qr"):
            fixed[0] = {**fixed[0], "recommend": True}
        web = ([{"title": WEB_INSTEAD, "detail": "这个 App 的登录页不让截屏，换成在电脑上用网页版查"}]
               if blocked and not any(SAME_WEB.search(o["title"]) for o in given) else [])
        rest = [o for o in given if not TAKE_WORDS.search(o["title"]) and not TELL_WORDS.search(o["title"])
                and not (kinds and SAME_WAY.search(o["title"]))
                and not (web and SAME_WEB.search(o["title"]))][:max(0, choice.MAX_OPTIONS - len(fixed) - len(web))]
        return {**{k: v for k, v in args.items() if k != "secrets"},
                "options": [*fixed, *rest, *web] or [{"title": "不用了", "detail": "换个办法，或者先不做"}],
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
        options, about = app_first.same_question(options)
        return {**args, "options": options, "about": about or str(args.get("about") or "").strip()[:40]}
    return args


FORM_BUTTONS = [{"title": "确定"}, {"title": "先不做"}]
SECRET_FIELD = re.compile(r"密码|口令|验证码|密钥|银行卡|CVV", re.I)


def _shown(block: dict, n: int) -> dict:
    """夹在要填的中间给人看的一块：和 show 的积木过同一道检查。"""
    try:
        got = blocks.check([block])
    except blocks.BlockError as e:
        raise blocks.BlockError(f"第 {n} 个没写 label，按给他看的积木算：{e}") from e
    if block.get("type") in ("images", "read", "page") or blocks.image_refs(got):
        raise blocks.BlockError(f"第 {n} 个：图和读到的内容先用 show 给他看，fields 里只放字")
    return got[0]


def _with_fields(args: dict) -> dict:
    """模型自己挑输入积木拼的表。密码不走这里（填的会原样留在聊天里），删除、登录、付款各有自己的卡片。"""
    if any(args.get(k) for k in ("confirm", "takeover", "qr", "secrets")):
        raise Rejected("fields 不和 confirm、takeover、qr、secrets 一起用：分两次问")
    if not isinstance(args["fields"], list) or not all(isinstance(f, dict) for f in args["fields"]):
        raise Rejected("fields 是一组输入积木，每个写 type、label")
    raw = args["fields"]
    asked = [f for f in raw if f.get("label")]
    if not asked:
        raise Rejected("fields 里没有要填的（写了 label 的）：只是给他看就用 show，只挑做法就用 options")
    if len(asked) > input_form.FIELDS_MAX:
        raise Rejected(f"要填的最多 {input_form.FIELDS_MAX} 样：只留做这件事少不了的")
    try:
        clean = iter(input_form.clean_fields(asked))
        mixed = [next(clean) if f.get("label") else {"show": _shown(f, n)} for n, f in enumerate(raw, 1)]
    except ValueError as e:
        raise Rejected(f"fields 不对：{e}") from e
    fields = input_form.inputs(mixed)
    if any(SECRET_FIELD.search(f["label"]) for f in fields):
        raise Rejected("账号密码、验证码不能写在 fields 里：用 secrets 要")
    rest = {k: v for k, v in args.items() if k not in ("fields", "questions")}
    if len(mixed) == 1 and fields[0]["type"] == "choice" and not args.get("options"):  # 只有一道单选：就是平常的选择题
        return {**rest, "options": choice.clean_options([{"title": o} for o in fields[0]["options"]])}
    buttons = [{"title": o["title"]} for o in choice.clean_options(args.get("options"))]
    if len(buttons) == 1:
        buttons.append(FORM_BUTTONS[1])
    return {**rest, "fields": mixed, "options": buttons or [dict(b) for b in FORM_BUTTONS]}


SAME_WAY = re.compile(r"验证码|短信|密码")  # 模型又写了一遍的登录方式：上面固定的几项已经有了
SAME_WEB = re.compile(r"网页版|网站")
SECRET_BOX = re.compile(r"密码|账号|账户|手机号|邮箱|验证码")
WEB_INSTEAD, ON_DEVICE = "改用网页版", "我在设备上自己登"
HIDDEN_MARK = "不让截屏"  # 设备页面禁止截屏时 driver 给的那句（automation/io/android/keyguard.HIDDEN_NOTE）的记号
SCAN_WAY = re.compile(r"(?:其他|其它|更多)(?:登录)?方式|更多登录")  # 直接写着「扫码登录」的，程序问的时候自己点开


def unopened_scan(args: dict, s: Situation) -> str:
    """要登录、还没给用户二维码：画面上能通到扫码、这件事里还没点过的那个入口；没有是空的。"""
    if HIDDEN_MARK in s.screen_note:  # 截不了屏：点开了也拿不到码
        return ""
    texts = [t for _, t in s.screen]
    if args.get("qr") and not any(t.startswith("输入框") and SECRET_BOX.search(t) for t in texts):
        return ""  # 说带二维码，画面上也没有填账号的框：码多半已经出来了
    if not secret_kinds(args) and "登录" not in str(args.get("question") or ""):  # 付钱之类的「我来操作」
        return ""
    return next((t for t in texts if len(t) <= 20 and "选中" not in t and SCAN_WAY.search(t)
                 and not any(t in x for x in s.done)), "")


WHERE_KEPT = re.compile(r"(?:邮件|邮箱|文件|附件|合同|通知|材料|文档|表格|单据|发票|录音|简历|证件|报告)[^。！？?\n]{0,10}"
                        r"(?:在哪|哪里|哪儿|哪个(?:邮箱|程序|软件|应用|App|地方|文件夹|位置))")
THING = re.compile(r"照片|图片|截图|相片|文件|表格|名单|合同|文档|简历|发票|录音|视频|压缩包|报告|清单|邮件|"
                   r"pdf|word|excel|ppt", re.I)
SEND_ME = re.compile(r"发(?:过来|给我|我|一下|来)|拖(?:进|到|过)|贴(?:过来|一下|出来)|"
                     r"传(?:上来|过来|给我|一下)|没(?:收到|看到|附)")
FOUND_BY_NAME = "找文件「"
FIND_FIRST = ("先自己找一遍再问：read_file 只写 find（名字里最可能有的一两个词）、不写 path；"
              "照片的名字常常是编号，写 kind: 图片 加 days（最近几天）；"
              "电脑、移动硬盘、接着的手机几秒就找完；没有再问")
EMPTY_HANDED = 160  # 交差的话这么短、说东西没收到：是空着手回来的，不是一份写好的回答


def _kept_somewhere(question: str, task: str) -> bool:
    """问东西放在哪，或者用户说了有这样东西（拍了张照片）、却要他再发一遍。"""
    return bool(WHERE_KEPT.search(question) or (THING.search(task) and THING.search(question) and SEND_ME.search(question)))


@rule("ask_user")
def _ask_user(tool: str, args: dict, s: Situation) -> dict:
    if _kept_somewhere(str(args.get("question") or ""), s.task) \
            and not any(x.startswith(FOUND_BY_NAME) for x in s.done):
        raise Rejected(FIND_FIRST)
    if app := app_first.needless(args, s):
        raise Rejected(f"设备上装着{app}，不用问用哪种：open 借那台设备（borrow: true），再用 device 的 open_app 打开它")
    if (NEEDLESS.search(str(args.get("question", ""))) and not RISKY.search(context(s))
            and not only_input(s.task) and not args.get("confirm")
            and not any(isinstance(o, dict) and o.get("preview") for o in args.get("options") or [])):  # 问的是想怎么看：该问
        raise Rejected("用户说得很清楚，不用确认，直接做")
    if s.tolerant and not RISKY.search(context(s)) and UNSURE_Q.search(str(args.get("question", ""))):
        raise Rejected("这类错了能重来：拿不准就挑最可能对的试一下，输了按画面上的办法重来，不用问用户")
    return args


@form("finish")
def _finish_form(tool: str, args: dict, s: Situation) -> dict:
    if "edits" in args:  # 退回以后只改几处：拼成完整的回答，后面的规矩照常过
        args = dict(args)
        edits = args.pop("edits")
        if s.draft and (edits or not str(args.get("result") or "").strip()):
            args["result"] = draft_edits.apply(s.draft, edits or [])
        elif not str(args.get("result") or "").strip():
            raise Rejected("没有退回的原稿可改：把完整的回答写进 result")
    elif s.draft and not str(args.get("result") or "").strip():  # 核对过没错、什么都没写：就交原稿
        args = {**args, "result": s.draft}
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


CHOOSE = re.compile(r"(?:选|用|按|要|定)(?:哪|第几)[^。！\n]{0,8}[？?]")  # 「你选哪个？」
CHOOSE_TAIL = 60
ONLY_LOOKED = ("滚动", "后退", "打开", "切到", "从头读", "搜索「", "看网页 ")  # 只是翻看：网页上本来就有红色的字，不是报错


@rule("finish")
def _finish(tool: str, args: dict, s: Situation) -> dict:
    result = str(args.get("result", ""))
    if s.done and red_alert(s.done[-1]) and not s.done[-1].startswith(ONLY_LOOKED):
        raise Rejected("刚做完的那一步冒出了红字提示，多半是没成功：先看清楚它说了什么。能重试就换个办法再试；"
                       "真的做不下去再用 fail 说明卡在哪")
    if not s.done and claims_change(result, " ".join([s.task, *s.steers])):
        raise Rejected("这件事里你什么都还没做，却说删了 / 改了 / 发了：没做过的不能说做了。用户的话是要你做就去做；"
                       "拿不准是让你做还是告诉你已经做过了，先查一下（比如 app_query 看还在不在），还拿不准就问")
    if not s.done and len(result) < EMPTY_HANDED and _kept_somewhere(result, s.task):
        raise Rejected(FIND_FIRST)
    if claims_saved(result, s):
        raise Rejected(NOT_SAVED)
    if claims_recorded(result, s):
        raise Rejected(NOT_RECORDED)
    if promised_only(result):
        raise Rejected(NOT_TOLD)
    if UNDERWAY.search(both_ends(result)) or about_to(result, " ".join([s.task, *s.steers])):
        raise Rejected("回答里说的是还在做（正在、继续、接下来）：事情没做完就接着做；真做不下去用 fail 说明卡在哪")
    if offers_lookup(result, s):
        raise Rejected("结尾在问要不要上网查：问的是事实，后台查一下就是用户要的，先 web_search 查了再答；查过了没有再照实说")
    if s.done and not s.unattended and CHOOSE.search(result.strip()[-CHOOSE_TAIL:]):
        raise Rejected("结尾在让用户选：交差了他就没法点、手上开着的东西也断了。改用 ask_user，options 每个方案一项"
                       "（detail 写它的好坏，来源标了推荐的 recommend: true），用户选了接着做")
    if PLACEHOLDER.fullmatch(result.strip()):
        raise Rejected("result 要写给用户的一句真话：做成了什么、结果是什么")
    if missing := not_read_through(args, s):
        if not s.read_enough:
            raise NotReadThrough(missing)
        if not SAID_PARTIAL.search(result):
            args = {**args, "result": f"{result}\n\n{PARTIAL_NOTE}"}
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
        _platforms(args, occasion, s)
        return args
    if not str(args.get("text", "")).strip() or not str(args.get("to", "")).strip():
        raise Rejected("进审核要写清楚发给谁（to）和内容（text）")
    if args.get("workflow") and not any(o.name == args["workflow"] and o.sends for o in s.operations):
        raise Rejected(f"「{args['workflow']}」不是能发送的现有工作流")
    return args


def _platforms(args: dict, occasion: str, s: Situation) -> None:
    """用户一次点了好几个平台、要先看：一次写完一起问，不写一个问一个。直接让发的一个一个来（写好一条发一条）。"""
    every = args.get("platforms")
    if every is not None and (not isinstance(every, list) or not all(str(p).strip() for p in every)):
        raise Rejected("platforms 写平台名字的列表")
    if every and occasion == "comment":
        raise Rejected("评论只写 platform，不写 platforms")
    if every and len(every) > 1 and args.get("direct"):
        raise Rejected("用户直接让发到好几个平台：一个平台写一条（platform + direct），发完一个再写下一个；"
                       "先给他看的才写 platforms，不写 direct")
    asked = platforms.named(" ".join([s.task, *s.steers]))
    mine = platforms.find(str(args.get("platform") or ""))
    if occasion != "comment" and not every and not args.get("direct") and not any("放进了审核" in x for x in s.done) \
            and len(asked) > 1 and mine in asked:
        raise Rejected(f"用户说了好几个平台（{'、'.join(p.name for p in asked)}）：要发的都写进 platforms，"
                       "一次写完放一起问；只要这一个就在 platforms 里只写它")


def asked_before(question: str, done: tuple[str, ...]) -> str:
    """这件事里问过、用户也答了的同一个问题（换了说法也算）：返回当时的回答，没有就空。"""
    from difflib import SequenceMatcher
    q = question.strip()
    if not q:
        return ""
    if "登录" in q:  # 换了个地方打开：那边怎么登是另一个问题
        done = done[max((i for i, x in enumerate(done) if x.startswith("打开 ")), default=0):]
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


# 退回几次还没读到底、放行交差时，程序补的一句实话；回答里自己说了就不补
PARTIAL_NOTE = "（没有翻到底，只看了翻出来的这些。）"
SAID_PARTIAL = re.compile(r"没(?:有|能)?(?:全部?)?(?:翻|滚|看|读|加载)(?:到底|到头|完|全)|只看了")


def scrolled_through(done: Sequence[str]) -> bool:
    """最后打开的这一页从头看到了尾：打开以后只往下滚过，滚到了底。"""
    at = next((i for i in range(len(done) - 1, -1, -1) if done[i].startswith("打开 http")), None)
    if at is None or " 失败：" in done[at]:
        return False
    after = [x for x in done[at + 1:] if x.startswith(("滚动", "点击", "切到", "后退"))]
    return bool(after) and all(x.startswith("滚动 down（") for x in after) and "已经到底" in after[-1]


OFF_SCREEN_LOOK = ("看了图", "搜索「", "看网页 ", LISTED, "已在后台开始")  # 答案来自照片、网上：和屏上开着什么无关
ON_SCREEN = ("打开", "滚动", "点击", "点了", "按", "划", "往", "切", "输入", "从头读", "截长图", "后退", "借", "等到", "网页加载")


def looked_elsewhere(done: Sequence[str]) -> bool:
    """这件事只看过照片、查过网，屏上一下没碰：画面是上一件事留下的，不拿它核对读没读到底。"""
    return any(x.startswith(OFF_SCREEN_LOOK) for x in done) and not any(x.startswith(ON_SCREEN) for x in done)


def not_read_through(args: dict, s: Situation) -> str:
    """用户要的是全部、到底：没滚到头、画面上还有没展开的，就不能说看完了。看不完的（信息流）照实说就行。"""
    if not s.screen and not any(x.startswith("滚动") for x in s.done):
        return ""  # 这件事没在画面上翻过内容（答案来自查视频、查网页、查软件）：没有「滚到头」这回事
    if looked_elsewhere(s.done):
        return ""
    everything, span = wants_all(s.task), span_of(s.task)  # 「最近三天的」「今天的」：一段时间里的全部，也要读到那段的头
    if not (everything or span) or ENDLESS.search(str(args.get("result", ""))):
        return ""
    scrolls = [x for x in s.done if x.startswith("滚动")]
    folded = [t for _, t in s.screen if FOLDED.search(t) and len(t) <= 20]
    if folded and everything:
        return f"画面上还有「{folded[0]}」没点开，用户要看全部。点开看完再回答；看不完就照实说看到了哪里"
    if any(x.startswith("截长图") and ("到头了" in x or "读全了" in x) for x in s.done):
        return ""  # 截长图读完了：到了底，或者要的那一段两头都看到了
    if span and any(("按范围读" in x[:12] and re.search("读全了：|两头的边界都看到了", x))
                    or (x.startswith("从网站接口") and "这段时间的都在这" in x) for x in s.done):
        return ""  # 按时间读过，程序说这一段读全了
    if scrolled_through(s.done):
        return ""  # 刚打开就在最上面，一路往下滚到了底：整页都看过了
    if span and not any(x.startswith("截长图") for x in s.done):
        return (f"用户要的是「{span}」这一段里的全部，画面上露出来的只是一部分（可能还停在上次看到的地方）："
                f"用 read_all 写 since（「{span}」）从最新的那头读，程序读到比它早的才停，照读到的回答")
    if not any("到头了" in x for x in scrolls) and len(scrolls) < SCROLL_ENOUGH:
        return ("用户要的是全部或最后的内容，可还没确认到头：一直往下（聊天记录往上）滚，滚到写着「到头了」再回答。"
                "内容一直加载不完，就照实说看了多少、还没看完")
    return ""
