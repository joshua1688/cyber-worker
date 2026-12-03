"""工具清单和参数说明（JSON Schema）：每一步给模型的工具都一样，前缀缓存才命中。

每组工具的硬规矩在同目录的 screen / look / read / media / web / app / flows / control / show.py，登记进 checks.FORM / RULES。
"""

from __future__ import annotations

import re

from cyber_worker.engine import choice
from cyber_worker.engine.planner.situation import (
    Situation,
)
from cyber_worker.engine.planner.tools.traits import having

NAME_MAX = 8  # 字幕上这一步的短名字最多几个字


NAME = {"type": "string", "description": f"字幕上这一步写的短名字：几个字说是画面上哪一块（≤{NAME_MAX} 字），"
                                          "按这一步现说，不抄 ask / look 那一长句"}


# 业界通用的操作（Playwright / browser-use 同名）：导航、标签页、下拉框、按住键、剪贴板、等待、读到头
GENERAL_TOOLS = {"go_back", "go_forward", "reload", "list_tabs", "switch_tab", "close_tab", "get_dropdown_options",
                 "select_option", "hold_key", "read_clipboard", "write_clipboard", "wait_for", "read_all", "extract",
                 "download_file"}


TOOLS = {"steps", "reuse_flow", "create_flow", "open", "click", "hover", "drag",
         "stroke", "read", "find", "type", "press_key", "scroll",
         "wait", *GENERAL_TOOLS,
         "save_flow",
         "to_review", "app_query", "app_do", "ask_user", "finish", "fail",
         "wait_agent", "job_kill", "use_skill", "show", "web_search", "web_fetch", "web_list", "zoom", "click_look",
         "drag_look", "sweep_look", "read_result"}


QUERIES_MAX = 3  # 一次 web_search 最多带几种搜法（同时搜，合成一份结果）


LIST_MAX, LIST_PAGES = 10, 10  # 一件事里最多抓几次列表、一次直接抓（交给模型看）最多几页


VIDEO_FIELDS = ("name", "summary", "length")  # 列下载的视频时每条可带的几样：名字 / 简介 / 时长


LIST_LAYOUTS = choice.PREVIEWS  # 同一批条目的排法，模型按内容自己挑：一行一条 / 大图卡片 / 表格


SHOW_KINDS = ("grid", "list", "table", "image")  # show 的几种给人看的方式：拼图 / 列表 / 表格 / 大图


APP_QUERIES = ("persona", "settings", "memory", "schedule", "review", "videos", "monitors", "apps", "audit")  # app_query 能查的


# 后台任务（background job）：跑很久的工具（play_game、video_download、video_brief、video_edit、video_find）一开始就返回任务编号，
# 主循环空出来接用户的话；
# 等它用 wait_agent（有新输入就醒：用户的话、完成通知），停它用 job_kill。任务在跑时只做这两件事和问用户
JOB_TOOLS = having(during_job=True)


# 按需加载技能（Agent Skills 的渐进加载）：目录里每项只给名字和一句说明，要用哪项模型自己说，程序再把整份说明和工具交给它
USE_SKILL = "加载技能目录里的一项本事：args `name`（目录里的英文名）。加载以后它的说明和工具就在手上，接着用它做事"


# 程序替模型算、替模型连着做的工具：说明书（大类）里写了才给，结果只给几个字，求快
SKILL_TOOLS = {
    "grid": "看格子地图：args `find`（要找的字的列表，如 [\"头\", \"果\"]）。回答每个字在第几行第几列（都从 0 数）",
    "route": "在格子地图上走过去，程序算最短路一口气按完：args `to`（目标的字，如 \"果\"）、`me`（自己的字，如 \"头\"）、"
             "`avoid`（不能走的字的列表，如 [\"墙\", \"身\"]）",
    "walk": "只看得到眼前的画面（第一人称迷宫）时连着走，程序每按一下看一眼，到岔路、前面被挡、出现新东西就停下交回给你："
            "args `dir`（往哪个方向走：东 / 南 / 西 / 北，程序自己转过去），或 `turn`（先按一下转向，如 \"Left\"）；"
            "可选 `to`（先沿走过的路回到地图上的某一格，如 \"2,3\"；或写看到过的东西，如 \"出口的门\"，走到它跟前进去）、"
            "`max`（最多按几下）、`key`（前进键，默认 Up）。"
            "你只管决定去哪，不用一下一下按",
    "play_game": "实时游戏（贪吃蛇这类蛇自己跑、一格零点几秒的）交给后台自己玩：它看画面、按键、边玩边学。"
                 "跟用户说时就说「我来玩」，不说控制器。"
                 "这是后台任务：一开始就返回任务编号，程序会等它打完再叫你（完成通知里有每局得分）。"
                 "args 可选 `rounds`（玩几局，默认 3，最多 10）。打开游戏以后用它，不要自己一下下按方向键",
    "video_download": "把网上的一个公开视频下到本机（放在视频页「下载的视频」里；视频文件的直接链接、网页里直接放着视频的，"
                      "都找不到时自己用 设置 › 解析服务 里的解析地址试）：args `url`（链接）。下不了就照实告诉用户原因。"
                      "这件事里一次下好几个、是同一部剧 / 同一个系列的，每个都带同一个 `series`（剧名，不带「第几集」）"
                      "和各自的 `episode`（第几集，数字）：放进一个剧集文件夹；只下一个、或者几个不相干的，不写"
                      "这是后台任务：一开始就返回任务编号，程序会等它下完再叫你（完成通知里有文件路径）。"
                      "要登录、没权限的下不了，照实告诉用户，不要绕过",
    "video_brief": "视频分析：按镜头切出一张张分镜图、拼成网格图，再把视频里说的话原样转成文字（不翻译，用户要求才翻成中文），"
                   "按时间放进对应的镜头。args `path`（本机上的视频文件路径）。"
                   "这是后台任务：一开始就返回任务编号，程序会等它做完再叫你（完成通知里有每个镜头说了什么）。"
                   "做完总结和分镜卡片会接在回答后面显示，"
                   "finish 只用一两句话说一共几个镜头、视频讲的是什么，不要说卡片在上面还是下面",
    "video_edit": "自动剪辑：把视频里多余的部分去掉，自然为主——说话中间的长停顿缩短，卡壳的「嗯、呃」、"
                  "说错了马上重说的半句删掉，录屏里很久没变化的地方快进。剪好的另存进视频页「剪好的视频」，原片不动。"
                  "句中的「啊」、结巴不剪（和前后的字连着念，切不干净，剪坏了还不如不剪）。"
                  "args `path`（本机上的视频文件路径；网上的先用 video_download 下下来）。"
                  "用户口述要剪哪段（「1 分 20 秒以后不要」「把 2:10 到 2:30 剪掉」「只要前一分钟」）就写 `cuts`："
                  "每段 [开始, 结束]，结尾写 \"end\"；「只要 A 到 B」就是剪掉 [0, A] 和 [B, end]；"
                  "只说了剪哪段就只剪这几段（`only` 默认 true），同时说要自动精剪才写 `only`: false。"
                  "用户要压到某个时长（「压到 5 分钟」「缩成一半」：一半按片长算出分钟数）就写 `target`；"
                  "说「以内」「不超过」「最多」再写 `limit`: true（上限，一定压到这个时长以内）。"
                  "用户说剪一下、剪短、精剪、去掉停顿 / 口头禅 / 废话时用。"
                  "这是后台任务：一开始就返回任务编号，程序会等它做完再叫你（完成通知里有剪了多少、剪了什么）。"
                  "做完结果卡片会接在回答前面显示，finish 只用一两句话说剪好了、主要剪了什么，不要说卡片在上面还是下面",
    "video_find": "在做过视频分析的视频里找东西、找片段，或者回答关于画面的问题，不用重新分析视频。"
                  "用户随口怎么问都按意思填这几个 args（不确定的就不写）："
                  "`what`（找什么：人、东西、事，或者用户描述的那一段，照用户的意思写）；"
                  "线索 `said`（大概说了什么）、`looks`（画面什么样）、`after` / `before`（在哪件事之后 / 之前）、"
                  "`span`（视频的哪一段，[开始, 结束]，0 = 开头、1 = 结尾，「后半段」写 [0.5, 1]）；"
                  "`order`（`time` 按时间：「第一次」「最后一次」「前两处」都是按时间；不写就是最像的在前）、"
                  "`from_end`（按时间从后往前数：「最后一次」「倒数第二次」写 true）、"
                  "`count`（要几个：「第一次」1、「前两处」2、「都找出来」写 -1；不写就是默认）、"
                  "`tally`（只问「出现了几次」写 true）、"
                  "`ask`（找到以后还要对着画面回答的问题，如「他头发是什么颜色」）；"
                  "`look_in`（去哪找：问长相、出现、穿着、动作写 `picture`，问说了什么写 `words`，两样都描述了写 `both`）；"
                  "`en`（要在画面里找的东西用英文写一句短语，给本机画面搜索用，如 `a man with green hair`；只找台词时不写）；"
                  "可选 `video`（视频名或文件路径，不写就是最近分析的那个）。"
                  "这是后台任务：一开始就返回任务编号，程序会等它找完再叫你（完成通知里有结果）。"
                  "找到的片段带分镜图显示在回答后面，finish 一两句话回答用户问的（几分几秒、几次、什么颜色）",
    "calc": "算数，不要心算：args `expr`（只能有数字和 + - * / ( )，如 \"12+3+8\"），"
            "或 `numbers`（数字列表）加 `op`（sum / min / max）",
}
TOOLS |= set(SKILL_TOOLS)


STEP_TOOLS = having(step=True)  # 新建流程时才用


SECRET_KINDS = choice.SECRET_KINDS


BATCH_TOOLS = having(batch=True)  # 键盘、鼠标的动作都能连着做；按看到的点也算（依次点击几样东西）


STR = {"type": "string"}


QUESTION_OPTION = {"type": "object", "properties": {"title": STR, "detail": STR, "recommend": {"type": "boolean"}},
                    "required": ["title"]}


QUESTIONS = {  # 一次问几道题（和 Claude Code 的 AskUserQuestion 一样：1–4 题，每题 2–4 项），后面的题可带 show_if
    "type": "array", "maxItems": choice.MAX_QUESTIONS,
    "description": f"拿不准的有好几件（先定 A，A 定了还要定 B）时一次问完，最多 {choice.MAX_QUESTIONS} 题，"
                   "用户一题一题点、最后一起提交；这时不写 options",
    "items": {"type": "object", "required": ["header", "question", "options"], "properties": {
        "header": {"type": "string", "description": f"这道题的小标签，{choice.HEADER_MAX} 字以内，如「怎么处理」"},
        "question": STR,
        "options": {"type": "array", "minItems": 2, "maxItems": choice.MAX_OPTIONS, "items": QUESTION_OPTION},
        "show_if": {"type": "object", "description": "前面某题选了某项才问这题", "properties": {
            "question": {"type": "integer", "description": "前面第几题（从 1 数）"},
            "answer": {"type": "string", "description": "那题的选项名"}}}}}}


DICT = {"type": "object", "additionalProperties": {"type": "string"}}


# 原生 tool calling 用的工具定义（OpenAI 格式的 JSON Schema）。详细用法在提示词「工具」一节，这里只给参数。
SUGGEST = {"type": "string", "description": "可选：用户接下来多半会说的一句（用他的口吻，像他自己打的字），"
            "只在做完的事顺带出一件很可能要做的小事、你又有把握时写；拿不准就不写。不建议发消息、付钱、删除这类"}


PARAMS: dict[str, tuple[dict, list[str]]] = {
    "reuse_flow": ({"flow": STR, "inputs": DICT}, ["flow"]),
    "create_flow": ({"name": STR, "app": STR, "description": STR, "variables": {"type": "array", "items": STR},
                     "inputs": DICT}, ["name", "app"]),
    "open": ({"target": STR,
              "background": {"type": "boolean", "description": "这件事不用人看着、在后台做完就行（下载文件、解析视频、抓数据）"
                             "写 true：直播窗不自动弹出给用户看；要用户看着、跟着学的不写"},
              "borrow": {"type": "boolean",
                         "description": "用用户已经开着的这个程序的窗口：搬到你屏幕上用，做完放回去、程序不关。"
                                        "用户说了要你用他开着的窗口（搬过来、借过来、用我开好的）才写 true；target 写程序名"},
              "window": {"type": "string", "description": "borrow 时程序开着好几个窗口：要借的那个窗口标题里的几个字"}},
             ["target"]),
    "click": ({"target": STR, "count": {"type": "integer"}, "button": {"type": "string", "enum": ["left", "right", "middle"]},
               "hold": {"type": "number"}, "modifiers": {"type": "array", "items": STR}}, ["target"]),
    "read": ({}, []),
    "find": ({"text": STR, "pattern": {"type": "string", "description": "正则：一次找出一批（「第(7\\d\\d|800)集」）"},
              "role": {"type": "string", "enum": ["link", "button", "textbox", "checkbox", "radio", "menuitem", "text"],
                       "description": "只找这一类控件"},
              "exact": {"type": "boolean", "description": "一字不差才算（找「第7集」不要「第17集」）"},
              "within": {"type": "string", "description": "只在这一块里找：那一块的编号，或那一块里的一段字"}}, []),
    "extract": ({"query": {"type": "string", "description": "要从这一页里挑出什么，一句话"}}, ["query"]),
    "zoom": ({"target": {"type": "string", "description": "可选：界面里相近的编号，只当提示；位置由程序看着截图找"},
              "name": NAME,
              "ask": {"type": "string", "description": "要看的是哪个东西、想看清什么：中间那张图上印的字、右上角的小图标是什么"},
              "text": {"type": "boolean", "description": "要认的是字、数字（小字、验证码、图上印的字）写 true："
                                                         "先交给认字的小模型，快得多；它没把握才再交给你看。看图里是什么东西就不写"}},
             ["ask"]),
    "click_look": ({"look": {"type": "string", "description": "要点的是画面上什么样的东西：有汽车的图片、宫格图里的第三张"},
                    "name": NAME,
                    "task": {"type": "string",
                             "description": "画面上是一道要点图的题（依次点击某几个字 / 图标、选出所有…）："
                                            "把题目原文一字不改抄进来，不写 look；"
                                            "程序把题目和图一起交给看图的模型做、按顺序点完"},
                    "looks": {"type": "array", "items": {"type": "string"},
                              "description": "依次点好几样时（点选验证：按顺序点足球、甜甜圈、蝴蝶）一次写全，"
                                             "按顺序点；不写 look"},
                    "all": {"type": "boolean", "description": "符合的全部都点（选图验证：选出所有有汽车的）；不写只点最像的一个"},
                    "within": {"type": "string", "description": "可选：在画面哪一块里找（那几张图所在的地方）；不写程序自己找"},
                    "again": {"type": "boolean", "description": "点过的不再点（再点会取消选中）；真要取消选中才写 true"},
                    "count": {"type": "integer", "description": "每处连点几下：要双击写 2；不写点一下"}},
                   []),
    "drag_look": ({"look": {"type": "string", "description": "按住拖的是画面上哪个东西：滑块、拼图块"},
                   "to_look": {"type": "string", "description": "要对准哪里：拼图缺口、空着的那一格"},
                   "moving": {"type": "string", "description": "可选：要对准的是跟着动的另一个东西时写它（拖滑块动的是拼图块）"},
                   "from_cell": {"type": "integer", "description": "一格一格的画面（换位拼图、消消乐）：从第几格拖，"
                                                                   "按行从左到右、从上到下数，1 开始；"
                                                                   "写了它就不写 to_look，look 写格子所在的那一块"},
                   "to_cell": {"type": "integer", "description": "和 from_cell 一起用：拖到第几格"},
                   "path": {"type": "boolean", "description": "要沿着通道一路拖过去、中途不能碰墙（走迷宫、沿路拖到终点）："
                                                            "写 true，to_look 写终点；路由程序照画面找，不用自己看路线"},
                   "within": {"type": "string", "description": "可选，和 path 一起用：通道在画面哪一块（那个迷宫）"}},
                  ["look"]),
    "sweep_look": ({"look": {"type": "string", "description": "按住滑的是画面上哪个东西：滑块、把手"},
                    "to_look": {"type": "string", "description": "滑轨的另一头（滑到底的地方）：滑轨最右端"},
                    "watch": {"type": "string", "description": "跟着滑块变的那块画面：圆形图片、里外两圈"},
                    "want": {"type": "string", "description": "滑到什么样算对，照题目说具体：图片转正（天在上、地在下）、"
                                                              "里圈和外圈对上拼成完整的图"}},
                   ["look", "to_look", "watch", "want"]),
    "hover": ({"target": STR}, ["target"]),
    "drag": ({"target": STR, "to": STR}, ["target", "to"]),
    "stroke": ({"shape": {"type": "string", "enum": ["path", "line", "rect", "ellipse", "polygon", "follow"]},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}},
                           "description": "path / line / polygon 经过的点 [[x, y], …]，0–1000；"
                                          "follow 一般写 looks 不写这里"},
                "looks": {"type": "array", "items": {"type": "string"},
                          "description": "follow 用：起点、终点长什么样（如 [\"绿色圆点\", \"红色圆点\"]），程序照画面找准；"
                                         "描一圈写起点和对面那段线，加 close；有了它不写 points"},
                "box": {"type": "array", "items": {"type": "number"},
                        "description": "rect / ellipse 的范围 [左, 上, 右, 下]，0–1000"},
                "target": {"type": "string", "description": "可选：在哪个控件里画（画布的编号），坐标按它算；不写按整个窗口"},
                "smooth": {"type": "boolean"}, "close": {"type": "boolean"}}, []),
    "type": ({"text": STR, "inputs": DICT}, ["text"]),
    "press_key": ({"key": STR}, ["key"]),
    "scroll": ({"direction": {"type": "string", "enum": ["up", "down", "left", "right"]}, "amount": {"type": "integer"},
                "target": STR, "edge": {"type": "boolean"}, "to": {"type": "number"}}, ["direction"]),
    "wait": ({"seconds": {"type": "number"}}, ["seconds"]),
    "wait_for": ({"text": STR, "state": {"type": "string", "enum": ["visible", "hidden", "load"]},
                  "seconds": {"type": "number"}}, []),
    "read_all": ({"direction": {"type": "string", "enum": ["down", "up"]}, "target": STR,
                  "picture": {"type": "boolean", "description": "控件里的字不全、和画面对不上时写 true：按画面截长图认字"},
                  "from": {"type": "string", "description": "可选：只读一段时，开头的标记（画面上会出现的字）。"
                                                           "读昨天的消息：{\"from\": \"昨天\", \"to\": \"今天\"}"},
                  "to": {"type": "string", "description": "可选：结尾的标记（如「今天」）；不写读到最后"}}, []),
    "go_back": ({}, []),
    "go_forward": ({}, []),
    "reload": ({}, []),
    "list_tabs": ({}, []),
    "switch_tab": ({"tab": {"type": "string", "description": "标签页的名字（包含就算）或第几个（从 1 数）"}}, ["tab"]),
    "close_tab": ({"tab": {"type": "string", "description": "不写就是正在看的这个"}}, []),
    "get_dropdown_options": ({"target": STR}, ["target"]),
    "select_option": ({"target": STR, "option": STR}, ["target", "option"]),
    "hold_key": ({"key": STR, "seconds": {"type": "number"}}, ["key", "seconds"]),
    "read_clipboard": ({}, []),
    "write_clipboard": ({"text": STR}, ["text"]),
    "download_file": ({"target": {"type": "string",
                                  "description": "画面上那个链接的编号、嗅探到的地址编号（s1 这样），"
                                                 "或者用户给的网址"}}, ["target"]),
    "steps": ({"list": {"type": "array", "items": {"type": "object", "properties": {
        "tool": {"type": "string", "enum": sorted(BATCH_TOOLS)}, "args": {"type": "object"}}, "required": ["tool", "args"]}},
        "repeat": {"type": "object", "description": "有规律的重复：{\"var\": \"n\", \"from\": 1, \"to\": 100}，list 只写一轮，"
                   "参数里的 {n} 每轮换成当前的数，程序按 n 依次展开"}},
        ["list"]),
    "save_flow": ({}, []),
    "to_review": ({"to": STR, "text": STR, "said": STR, "why": STR, "flow": STR}, ["to", "text"]),
    "app_query": ({"what": {"type": "string", "enum": list(APP_QUERIES)}}, ["what"]),
    "app_do": ({"action": STR, "args": {"type": "object", "description": "这一项要的参数，见软件操作清单"},
                "more": {"type": "array", "items": {"type": "object", "properties": {"action": STR, "args": {"type": "object"}}},
                         "description": "接着一起做的几项（同样 {action, args}）：要做好几项时一次写完，不用一项问一次"},
                "answer": {"type": "string", "description": "改完要跟用户说的那一两句：意思明确、改完就算做完时写上，"
                           "改成了就当 finish，不用再问一次；还要接着做别的、或者要先看改的结果再说，就不写"}}, ["action"]),
    "ask_user": ({"question": STR, "about": STR,
                  "confirm": {"type": "string", "description": "删东西前确认：要删的是什么、删了会怎样"},
                  "secrets": {"type": "array", "items": {"type": "string", "enum": list(SECRET_KINDS)},
                              "description": "要用户的账号、密码才能往下做时写要哪几样：多一项「告诉你…，你来填」，"
                              "账号、验证码照原文给你，密码只拿到代号（{密码1}），type 写代号；不写在 question 里让用户直接打"},
                  "takeover": {"type": "boolean", "description": "付款要用户自己来，写 true："
                               "第一项自动是「我来操作」（窗口交到用户屏幕上，他弄完交还给你），options 只写别的做法"},
                  "options": {"type": "array", "items": {"type": "object", "properties": {
                      "title": STR, "detail": STR,
                      "changes": {"type": "array", "items": STR, "description": "改设置时：这一项会改哪几条，如 [\"脾气 −2\"]"},
                      "recommend": {"type": "boolean", "description": "这一项明显比别的更可能才写 true；几项差不多就都不写"},
                      "preview": {"type": "string", "enum": list(choice.PREVIEWS),
                                  "description": "拿不准怎么排给用户看时：这一项是哪种排法，页面画个小示意图"}},
                                                         "required": ["title"]}},
                  "questions": QUESTIONS}, ["question"]),
    "finish": ({"result": STR, "sure": {"type": "boolean"}, "suggest": SUGGEST,
                "attach": {"type": "string", "enum": ["found"],
                           "description": "found：把最近一次 find 找到的原文全部附在回答后面（程序贴，你不用抄）"}}, ["result"]),
    "fail": ({"reason": STR}, ["reason"]),
    "grid": ({"find": {"type": "array", "items": STR}}, ["find"]),
    "route": ({"to": STR, "me": STR, "avoid": {"type": "array", "items": STR}}, ["to"]),
    "walk": ({"dir": STR, "to": STR, "turn": STR, "max": {"type": "integer"}, "key": STR}, []),
    "play_game": ({"rounds": {"type": "integer"}}, []),
    "video_brief": ({"path": STR}, ["path"]),
    "video_edit": ({"path": STR,
                    "cuts": {"type": "array", "items": {"type": "array", "items": STR, "minItems": 2, "maxItems": 2},
                             "description": "用户口述要剪掉的几段，每段 [开始, 结束]：时间写秒数或 \"1:20\"，"
                                            "剪到结尾结束写 \"end\"，从开头剪开始写 0"},
                    "only": {"type": "boolean", "description": "只剪 cuts 这几段、别的不动（默认）；"
                                                               "用户同时要自动精剪写 false"},
                    "target": {**STR, "description": "用户要把视频压到多长（如 \"5分钟\"、\"300\"）：自动精剪后还长，"
                                                     "就按内容重要性删不重要的句子，差一点再整体轻微加速"},
                    "limit": {"type": "boolean", "description": "target 是上限：用户说「以内」「不超过」「最多」写 true，"
                                                                "剪出来一定不超过；说「左右」「大概」写 false（可以差一点）"},
                    "force": {"type": "boolean", "description": "只剩要紧内容还超、用户选了硬压到 target 时写 true："
                                                                "要紧的句子也删"},
                    "keep": {"type": "array", "items": {"type": "array", "items": STR, "minItems": 2, "maxItems": 2},
                             "description": "用户说要留着的几段 [开始, 结束]（问过拿不准的几段、用户说留的）"},
                    "decided": {"type": "boolean", "description": "拿不准的几段已经问过用户、照用户挑的写好了 cuts / keep："
                                                                  "写 true，不再问"}}, ["path"]),
    "video_download": ({"url": STR, "series": STR, "episode": {"type": "integer"}}, ["url"]),
    "video_find": ({"what": STR, "said": STR, "looks": STR, "after": STR, "before": STR,
                    "span": {"type": "array", "items": {"type": "number"}},
                    "order": {"type": "string", "enum": ["match", "time"]},
                    "from_end": {"type": "boolean"}, "count": {"type": "integer", "description": "要几个，全部写 -1"},
                    "tally": {"type": "boolean"},
                    "doing": {"type": "boolean",
                              "description": "用户要知道找到的每一处在干嘛、发生了什么：逐段看画面写一句（每段多十几秒）"},
                    "ask": STR, "look_in": {"type": "string", "enum": ["picture", "words", "both"]}, "en": STR,
                    "video": {"type": "string", "description": "在哪个视频里找（视频名或用户的叫法）。只有接着聊刚才那个视频"
                              "（他、这个、里面）才不写；问到别的人和事，先想是哪个视频里的再写"},
                    "query": STR}, []),
    "wait_agent": ({"timeout_ms": {"type": "integer", "description": "最多等多久（毫秒），默认 600000"}}, []),
    "job_kill": ({"job": STR}, ["job"]),
    "use_skill": ({"name": {"type": "string", "description": "技能目录里的英文名"}}, ["name"]),
    "show": ({"kind": {"type": "string", "enum": list(SHOW_KINDS)}, "title": STR, "video": STR,
              "groups": {"type": "array", "items": {"type": "object", "properties": {
                  "title": STR, "note": STR, "shots": {"type": "array", "items": {"type": "integer"}},
                  "video": {"type": "string", "description": "这组镜头是哪个视频的（几个视频放一起时写）"}}},
                  "description": "这一段没有就把 shots 写成空数组，卡片上放一张空图"},
              "rows": {"type": "array", "items": {"type": "object", "properties": {
                  "shot": {"type": "integer"},
                  "title": {"type": "string", "description": "这一行的标题，一短句（如「第1集 · 衣物被撩起」）"},
                  "time": {"type": "string", "description": "时间；带了 shot 就不用写，图上已经标了"},
                  "text": {"type": "string", "description": "标题下面的说明：这一段在干嘛、简介，一两句"}, "small": STR,
                  "video": {"type": "string", "description": "带 shot：这个镜头是哪个视频的（几个视频放一起时写）；"
                            "不带 shot：这一行是某个下载的视频，带上它的封面。别的行有图、这一行没有，就放一张空图"},
                  "url": {"type": "string", "description": "这一行的网址（读到的、搜到的），显示在标题下面，点网址打开"}}}},
              "links": {"type": "string",
                        "description": "列抓到的清单（名字 + 链接）：last = 最近抓的那份，"
                                       "或「最近抓到的清单」里的编号；内容程序填"},
              "items": {"type": "array", "items": {"type": "integer"},
                        "description": "和 links 一起用：只要清单里的哪几条（编号），不写就是全部"},
              "videos": {"type": "array", "items": STR,
                         "description": "列下载的视频：[\"all\"] 全部，[\"last\"] 刚才那张卡片上的那几个，或视频名；内容程序填"},
              "covers": {"type": "boolean", "description": "和 videos 一起用：每条带上视频封面"},
              "fields": {"type": "array", "items": {"type": "string", "enum": list(VIDEO_FIELDS)},
                         "description": "和 videos 一起用：每条带哪几样（名字 / 简介 / 时长），按用户要的挑，不写就是名字和简介"},
              "layout": {"type": "string", "enum": list(LIST_LAYOUTS),
                         "description": "list 怎么排，看内容和用户的话自己挑：rows 一行一条 / cards 两列大图卡片 / table 表格"},
              "columns": {"type": "array", "items": STR},
              "cells": {"type": "array", "items": {"type": "array", "items": STR}},
              "shots": {"type": "array", "items": {"type": "integer"}}, "captions": {"type": "array", "items": STR},
              "answer": {"type": "string", "description": "给用户的最后回答（一两句）：写了就当 finish，这件事到此做完"},
              "suggest": SUGGEST},
             ["kind"]),
    "web_search": ({"query": {"type": "string", "description": "要搜的词：只写要查的东西，不带用户的名字、聊天内容这类个人信息"},
                    "queries": {"type": "array", "items": STR,
                                "description": f"另外几种搜法（一共最多 {QUERIES_MAX} 种，同时搜）：中英文各一种或换个说法"},
                    "allowed_domains": {"type": "array", "items": STR}, "blocked_domains": {"type": "array", "items": STR}},
                   ["query"]),
    "web_fetch": ({"url": {"type": "string", "description": "搜索结果里或用户给的网址"},
                   "focus": {"type": "string", "description": "这次在网页里要找什么（一句话）：只交回和它相关的段落"}},
                  ["url"]),
    "web_list": ({"url": {"type": "string", "description": "用户给的、搜到的、或前面抓到 / 读到的网址"},
                  "pages": {"type": "integer", "description": f"从这一页起往后抓几页，默认 1；超过 {LIST_PAGES} 页转成后台任务、"
                                                             "抓完存成表格；-1 = 抓到最后一页"}}, ["url"]),
    "read_result": ({"id": {"type": "integer", "description": "结果编号（#后面的数）"},
                     "from": {"type": "integer", "description": "从第几个字起，不写从头"}}, ["id"]),
    "calc": ({"expr": STR, "numbers": {"type": "array", "items": {"type": "number"}},
              "op": {"type": "string", "enum": ["sum", "min", "max"]}}, []),
}


def first_sentence(text: str) -> str:
    """技能工具的第一句（做什么）：完整用法在加载了技能以后的「这一类还能用的工具」里。"""
    return re.split(r"[：。]", text, maxsplit=1)[0][:60]


def tool_specs(s: Situation) -> list[dict]:
    """全部工具，每一步都一样（顺序、字段都不变）：模型服务把工具定义排在提示词最前面，这一步多一个、少一个，
    后面两万多字的前缀缓存就全废了，要重读二三十秒。这一步能不能用某个工具由 check 拦（技能没加载、后台任务在跑），
    给模型看的说明在提示词和这一步的消息里。每个都要带 think（给用户看的一句话）。"""
    names = [t for t in PARAMS if t != "use_skill" or s.catalog]  # 技能目录每次都一样：有就一直有
    out = []
    # think / note / reply / goal 怎么写在提示词里讲过一遍：每个工具都重复一遍说明太占地方
    talk = {"reply": {"type": "string"}, "goal": {"type": "string"}, "strategy": {"type": "string"},
            "deviates": {"type": "boolean"},
            "parts": {"type": "array", "items": {"type": "string"}}, "part_done": {"type": "integer"}}
    for name in names:
        props, required = PARAMS[name]
        desc = (first_sentence(SKILL_TOOLS[name]) + "（属于某项本事：加载后提示词里有完整用法）" if name in SKILL_TOOLS
                else USE_SKILL if name == "use_skill" else f"见提示词「工具」一节的 `{name}`")
        out.append({"type": "function", "function": {"name": name, "description": desc, "parameters": {
            "type": "object", "properties": {
                "think": {"type": "string"}, "note": {"type": "string"}, **talk, **props},
            "required": ["think", *required]}}})
    return out
