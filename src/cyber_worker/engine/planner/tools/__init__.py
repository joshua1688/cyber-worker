"""工具清单和参数说明（JSON Schema）：每一步给模型的工具都一样，前缀缓存才命中。

每组工具的硬规矩在同目录的 screen / look / read / media / web / app / workflows / control / show.py，登记进 checks.FORM / RULES。
"""

from __future__ import annotations

import re

from cyber_worker.engine import choice
from cyber_worker.engine import form as input_form
from cyber_worker.engine.planner import blocks
from cyber_worker.engine.planner.situation import (
    FILES_AT_ONCE,
    Situation,
)
from cyber_worker.engine.planner.tools import merged
from cyber_worker.engine.planner.tools.traits import having

NAME_MAX = 8  # 字幕上这一步的短名字最多几个字


NAME = {"type": "string", "description": f"字幕上这一步写的短名字：几个字说是画面上哪一块（≤{NAME_MAX} 字），"
                                          "按这一步现说，不抄 ask / look 那一长句"}


# 业界通用的操作（Playwright / browser-use 同名）：导航、标签页、下拉框、按住键、剪贴板、等待、读到头
GENERAL_TOOLS = {"go_back", "go_forward", "reload", "list_tabs", "switch_tab", "close_tab", "get_dropdown_options",
                 "select_option", "hold_key", "read_clipboard", "write_clipboard", "wait_for", "read_all", "extract",
                 "download_file"}


GESTURE_KINDS = ("pinch", "rotate", "multi_swipe", "hold_drag", "hold_tap")  # 手机 / 平板上的多指手势、长按拖动
DEVICE_ACTIONS = ("open_app", "notifications", "quick_settings", "close_panels", "landscape", "portrait", "auto_rotate")

TOOLS = {"steps", "reuse_workflow", "create_workflow", "open", "click", "hover", "drag",
         "stroke", "read", "find", "type", "press_key", "scroll", "swipe", "gesture", "adjust_picker",
         "device", "wait", "calc", *GENERAL_TOOLS,
         "save_workflow",
         "to_review", "app_query", "app_do", "ask_user", "finish", "fail",
         "wait_agent", "job_kill", "use_skill", "show", "web_search", "web_fetch", "web_list", "zoom", "click_look",
         "drag_look", "sweep_look", "hover_look", "read_result", "screenshot", "count_look", "listen", "chat_along",
         "scroll_to_item",
         "choose_file", "see_image", "glance", "capture_desktop", "mcp_call", "run_agent", "list_files", "read_file",
         "save_file", "convert_files", "move_files"}


SHOT_TO: dict[str, dict] = {  # 截好的图另外送到哪（screenshot / capture_desktop）
    "copy": {"type": "boolean", "description": "截完放进剪贴板（用户说了复制才写）"},
    "save": {"type": "string", "description": "存到哪个文件夹（用户说了才写）：downloads 是「下载」，或者完整路径"}}


CHAT_STYLES = {  # chat_along 的对话风格（conversation style），每种一份 prompts/chat_style_<名字>.md
    "dating": "约会社交：跟有好感、还没确定关系的人聊",
    "banter": "调侃互损（banter）：嘴毒有梗、不带脏字。对方是聊天机器人，或者用户、对方说了别骂脏话、别攻击人时用这个",
    "roast": "吐槽对战（roast battle）：带脏字的对骂，用户明说要骂、对方又不是聊天机器人才用"}
EN_MAX = 3  # count_look 一次最多试几种英文说法


QUERIES_MAX = 6  # 一次 web_search 最多带几个词（同时搜，合成一份结果）
PAGES_AT_ONCE = 6  # 一次 web_fetch 最多同时读几个网页


LIST_MAX, LIST_PAGES = 10, 10  # 一件事里最多抓几次列表、一次直接抓（交给模型看）最多几页


VIDEO_FIELDS = ("name", "summary", "length")  # 列下载的视频时每条可带的几样：名字 / 简介 / 时长


LIST_LAYOUTS = choice.PREVIEWS  # 同一批条目的排法，模型按内容自己挑：一行一条 / 大图卡片 / 表格


SHOW_KINDS = ("blocks", "grid", "list", "table", "image")  # show 的几种给人看的方式：积木自己搭 / 拼图 / 列表 / 表格 / 大图


APP_QUERIES = ("persona", "daily", "settings", "voices", "memory", "schedule", "review", "videos", "monitors", "apps", "audit",
               "wingman", "rules", "device", "phones", "lessons", "things", "recordings", "edits", "failed_tasks",
               "failed_steps", "services", "model_usage", "editor")  # app_query 能查的


# 后台任务（background job）：跑很久的工具（play_game、play_cards、video_download、video_brief、video_edit、video_find）
# 一开始就返回任务编号，
# 主循环空出来接用户的话；
# 等它用 wait_agent（有新输入就醒：用户的话、完成通知），停它用 job_kill。任务在跑时只做这两件事和问用户
JOB_TOOLS = having(during_job=True)


# 按需加载技能（Agent Skills 的渐进加载）：目录里每项只给名字和一句说明，要用哪项模型自己说，程序再把整份说明和工具交给它
USE_SKILL = ("加载技能目录里的一项本事：args `name`（目录里的英文名）。加载以后它的说明和工具就在手上，接着用它做事；"
             "也用来加载「软件操作清单」里一类的参数用法（name 写 app.类名）")


# 程序替模型算、替模型连着做的工具：说明书（大类）里写了才给，结果只给几个字，求快
SKILL_TOOLS = {
    "find_app": "在应用市场里按名字找安卓应用的安装包：args `name`（全名，别用简称）。回每个的包名、大小、开发公司、下载地址；"
                "只找，不下载",
    "install_app": "把一个安卓应用装到接着的手机 / 平板上（程序下载、核对包名和签名、装好、看装上没有）："
                   "args `app`（应用名）、`package`（包名）、`url`（安装包的下载地址，官网的或者 find_app 给的）"
                   "或 `path`（已经下好的文件）、可选 `device`（接着好几台时写叫法）。"
                   "核对不出是不是原版时：用户说过照装就带 `unverified_ok`: true 装，没说过先问他",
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
    "play_cards": "比大小、出完牌赢的牌（斗地主、跑得快这类）交给后台自己打：认牌桌、按规则算出牌、点牌、点出牌，"
                  "叫地主按牌好坏，充值购买的框只关不点。每手都问你来不及出牌倒计时，打开牌桌以后用它，不要自己一张张点。"
                  "跟用户说时就说「我来打」。这是后台任务：一开始就返回任务编号，程序会等它打完再叫你（完成通知里有输赢）。"
                  "args 可选 `rounds`（打几局，默认 1，最多 10）、`game`（游戏名，程序名里看不出是斗地主还是跑得快时写）、"
                  "`rules`（程序不认得的牌：照规则写一份；不写就照游戏自己的「提示」出）",
    "video_download": "把网上的一个公开视频下到本机（放在视频页「下载的视频」里；视频文件的直接链接、m3u8 播放列表（HLS 分片流，"
                      "自动合成一个 mp4，不用别的软件）、网页里直接放着视频的，"
                      "都找不到时自己用 设置 › 解析服务 里的解析地址试）：args `url`（链接）。下不了就照实告诉用户原因。"
                      "这件事里一次下好几个、是同一部剧 / 同一个系列的，每个都带同一个 `series`（剧名，不带「第几集」）"
                      "和各自的 `episode`（第几集，数字）：放进一个剧集文件夹；只下一个、或者几个不相干的，不写。"
                      "`url` 是列着很多集的网页（剧的详情页）时一定要写 `episode`，程序按它挑那一集；"
                      "有那一集自己的地址就直接用，地址要完整，后面带「…」的是没显示完，不能用。"
                      "这是后台任务：一开始就返回任务编号，程序会等它下完再叫你（完成通知里有文件路径）。"
                      "要登录、没权限的下不了，照实告诉用户，不要绕过",
    "video_brief": "视频分析：按镜头切出一张张分镜图、拼成网格图，再把视频里说的话原样转成文字（不翻译，用户要求才翻成中文），"
                   "按时间放进对应的镜头。args `path`（本机上的视频文件路径）。"
                   "分析过的视频直接拿出现成的分镜卡片（要看分镜和文字稿就用它，不用 app_do 在页面上打开）；"
                   "用户明说重新分析才带 `again: true`。"
                   "从助手自己的录像里剪一段、做个多长的片子，不用先分析，直接 video_edit。"
                   "这是后台任务：一开始就返回任务编号，程序会等它做完再叫你（完成通知里有每个镜头说了什么）。"
                   "做完总结和分镜卡片会接在回答后面显示，"
                   "finish 只用一两句话说一共几个镜头、视频讲的是什么，不要说卡片在上面还是下面",
    "video_edit": "自动剪辑：把视频里多余的部分去掉，自然为主——说话中间的长停顿缩短，卡壳的「嗯、呃」、"
                  "说错了马上重说的半句删掉，录屏里很久没变化的地方快进。剪好的另存进视频页「剪好的视频」，原片不动。"
                  "句中的「啊」、结巴不剪（和前后的字连着念，切不干净，剪坏了还不如不剪）。"
                  "args `path`（本机上的视频文件路径；网上的先用 video_download 下下来）。"
                  "用户口述要剪哪段（「1 分 20 秒以后不要」「把 2:10 到 2:30 剪掉」）就写 `cuts`："
                  "每段 [开始, 结束]，结尾写 \"end\"；"
                  "只说了剪哪段就只剪这几段（`only` 默认 true），同时说要自动精剪才写 `only`: false。"
                  "「剪下来」「单独剪出来」「只要」和「剪掉」正相反，是只留那一段，不用 `cuts`，按用户的话照这样写："
                  "「把 X 那段剪下来」→ {what: \"X\"}；"
                  "「X 那段，前面多留 5 秒，后面多留 3 秒」→ {what: \"X\", pad_before: 5, pad_after: 3}；"
                  "「做个 1 分钟的，里面要有 X，前后你看着留」→ {what: \"X\", target: \"1分钟\"}；"
                  "「X 那段前面留 4 秒，一共凑够 1 分钟」→ {what: \"X\", pad_before: 4, target: \"1分钟\"}；"
                  "「1:20 到 1:50 单独剪出来」→ {clip: [[\"1:20\", \"1:50\"]]}。"
                  "要剪成好几条的，写 `clips` 一次交代完：每条 {what, clip}，写法同上，程序一条接一条剪，不要一条一条地调。"
                  "起止和前后补多少都由程序算：不要自己加减秒数，不要把多留的算进 clip，以前剪过的时间也不要拿来当起止；"
                  "没说多留就不写 pad。助手自己的录像只写 what，不用 clip，也不用先 video_find、video_brief；"
                  "别的视频先 video_find，把它给的时间原样写进 clip，what 也写上。"
                  "用户要压到某个时长（「压到 5 分钟」「缩成一半」：一半按片长算出分钟数）就写 `target`；"
                  "说「以内」「不超过」「最多」再写 `limit`: true（上限，一定压到这个时长以内）。"
                  "用户说剪一下、剪短、精剪、去掉停顿 / 口头禅 / 废话时用。"
                  "这是后台任务：一开始就返回任务编号，程序会等它做完再叫你（完成通知里有剪了多少、剪了什么）。"
                  "做完结果卡片会接在回答前面显示，finish 只用一两句话说剪好了、主要剪了什么，不要说卡片在上面还是下面",
    "to_tablet": "把视频 / 图片放进用数据线接着的手机 / 平板的相册"
                 "（要从手机上的应用发图、发视频时用；微信发朋友圈视频手机能到 5 分钟，电脑版只有 30 秒）。"
                 "放好后把它的投屏窗口借过来，自己打开应用发。"
                 "args `path`（本机文件的完整路径，从 / 开头）、可选 `text`（要配的字：放进剪贴板，用户在平板上粘贴）",
    "subtitle_stack": "叠字幕图：做过视频分析的视频里连着的几句台词，做成一张图——第一句用整张画面，后面每句只截字幕那一条，"
                      "依次叠在下面。画面里自带字幕就截画面上的（比文字稿准），没有就把台词写上去。几秒就好，不用先 video_find。"
                      "args `video`（视频名，不写是最近在聊的那个）、`from` / `to`（用户说的大概时间，如 \"8:46\"）、"
                      "`said`（用户引的台词原话，照抄；可以只有其中几句、和文字稿有出入，程序会把对上的第一句到最后一句中间的都收进去）。"
                      "`from` 和 `said` 至少写一个。用户要放进「下载」（下载文件夹）写 `save`: true。"
                      "做好图片卡片接在回答后面，finish 一两句说做了哪几句",
    "video_find": "在做过视频分析的视频里找东西、找片段，或者回答关于画面的问题，不用重新分析视频。"
                  "用户随口怎么问都按意思填这几个 args（不确定的就不写）："
                  "`what`（找什么：人、东西、事，或者用户描述的那一段，照用户的意思写）；"
                  "线索 `said`（大概说了什么）、`looks`（画面什么样）、"
                  "`after` / `before`（在哪件事之后 / 之前，也能写几分几秒，如 `0:10`）、"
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
    "net_list": "看抓包记录：你打开的网页、接着的手机 / 平板在后台发了哪些请求、收到了什么（HTTP / HTTPS / WebSocket 都记着）。"
                "它是数据来源，画面上看不到、读不全的都先来这里找：视频和音频的真实地址、安装包和文档的下载地址、图片原图、"
                "评论 / 帖子 / 商品 / 搜索结果的完整数据、任何接口的请求和响应。"
                "args 都可选：`site`（网站，如 bilibili.com）、`kinds`（资源类型列表：document 网页 / api 接口 / "
                "file 文件下载（安装包、文档、压缩包）/ image 图片 / "
                "media 音视频 / script / style / font / ws）、`contents`（认出的内容类型列表：comment 评论 / post 帖子 / "
                "video 视频 / product 商品 / user 用户 / message 消息 / article 文章）、`text`（关键字）加 `scopes`（在哪找："
                "url / req_headers / req_body / resp_headers / resp_body，默认只找网址）、`minutes`（最近几分钟，默认全部）、"
                "`status_from` / `status_to`、`errors`（true = 只要出错的）。回每条的编号、方法、状态、类型、大小、网址",
    "net_get": "看一条网络请求的详情：args `id`（net_list 给的编号）、`part`（body 响应正文，默认；有认出的一条条就给"
               "一条条：谁、说了什么、时间、赞数、头像网址；headers 请求和响应头；request 请求正文；items 只要认出的）。"
               "屏幕上读不全、读不到的（完整评论、头像、准确时间、视频真实地址），先在这里找",
    "net_save": "把一条网络请求的响应正文存成文件（图片、视频、接口数据）：args `id`。存好给路径，要给用户用 finish 的 files",
    "click_capture": "点一下画面上的控件，同时看它引出的网络请求：args `target`（控件编号）、`wait`（最多等几秒，默认 4）。"
                     "数据、地址藏在按钮后面时用（展开回复、加载更多、下一页、切到「最新」、点开详情、点「下载」「播放」）：回这一下新来的请求、"
                     "文件和视频的完整地址、"
                     "认出的一条条（谁、说了什么、时间、赞数），和接口还有没有下一页。比点完再滚屏读快得多",
    "net_more": "照抓到的接口直接要后面几页，不再一屏屏点、滚：args `id`（net_list / click_capture / read_all 给的、"
                "说了「后面还有」的那条请求编号）、`pages`（要几页，默认 5，最多 20）、"
                "`limit`（最多多少条，默认 100，最多 1000）。"
                "GET 和查数据用的 POST（翻页写在请求正文里、GraphQL 查询）都行，会改东西的请求不拿来翻页；"
                "只读数据，用网页窗口现在的登录状态；网站拒了（地址带签名、要登录）会说，"
                "就改用 click_capture 点「下一页 / 加载更多」",
    "net_replay": "重放一条请求：照抓到的再发一次，不用点画面。什么请求都能发（领取、点赞、提交、查询……），"
                  "只发一次，登录凭证自动换成最近的。用户要做的操作存过请求、或点名要重放时用。"
                  "args `id`（net_list / click_capture 给的编号）或 `name`（存过的请求的名字）；"
                  "要改再发就写 `fields`（只改几个参数：{字段: 新值}，JSON 里层的用点隔开，如 data.count）、"
                  "`body`（整个换掉正文）、`url`、`method`、`headers`（值写空字符串 = 去掉）；"
                  "`save_as`（起个名字存下来，以后写 name 就能重放；抓包记录几天就清，要定时重放的必须存）、"
                  "`send`（false = 只存不发）。"
                  "还没抓到那个请求：先用 click_capture 点一次那个按钮，从它引出的请求里挑真正做这件事的那条。"
                  "回来的有 HTTP 状态、接口自己说的话、响应正文：状态 200 不等于成功，要看内容判断"
                  "（成功 / 已经做过 / 要登录 / 参数不对），再用平常的话告诉用户成没成、对方怎么说",
}
TOOLS |= set(SKILL_TOOLS)


STEP_TOOLS = having(step=True)  # 新建工作流时才用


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
FILES = {"type": "array", "items": {"type": "string"}, "maxItems": 10,
         "description": "要把文件本身给用户的（「发我」「把文件给我」）：本机文件的完整路径，程序把文件传过去"}


PARAMS: dict[str, tuple[dict, list[str]]] = {
    "reuse_workflow": ({"workflow": STR, "inputs": DICT}, ["workflow"]),
    "create_workflow": ({"name": STR, "app": STR, "description": STR, "variables": {"type": "array", "items": STR},
                     "inputs": DICT}, ["name", "app"]),
    "open": ({"target": STR,
              "background": {"type": "boolean", "description": "这件事不用人看着、在后台做完就行（下载文件、解析视频、抓数据）"
                             "写 true：直播窗不自动弹出给用户看；要用户看着、跟着学的不写"},
              "borrow": {"type": "boolean",
                         "description": "用用户已经开着的这个程序的窗口：搬到你屏幕上用，做完放回去、程序不关。"
                                        "用户说了要你用他开着的窗口（搬过来、搬进直播窗、借过来、用我开好的）"
                                        "才写 true；target 写程序名"},
              "window": {"type": "string", "description": "borrow 时程序开着好几个窗口：要借的那个窗口标题里的几个字"},
              "new": {"type": "boolean", "description": "用户自己正开着这个程序，另开一份你自己用，不碰他的窗口："
                      "用户说新开、另开一个的，或者只是借这个程序查东西、算东西的，写 true。"
                      "要用他登录的账号、他窗口里的内容的（聊天、邮件、浏览器）不行，那要 borrow"},
              "again": {"type": "boolean",
                        "description": "关掉重新打开（只能是你自己开的程序，用户的不碰）：程序停在结束画面、"
                                       "找不到重新开始的按钮、刷新也没用时写 true"}},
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
    "count_look": ({"look": {"type": "string", "description": "要数的是什么（中文，给人看）：苹果、红色的车"},
                    "en": {"type": "array", "items": {"type": "string"}, "maxItems": EN_MAX,
                           "description": "同一样东西的 1–3 个英文说法，按顺序试，用第一个数出东西的："
                                          "先写它的名字（apple、red car），"
                                          "游戏、图标、画出来的东西再加一个按样子说的（颜色 + 形状：colored block、round icon），"
                                          "真实名字常认不出它们"},
                    "within": {"type": "string", "description": "可选：只数这一块里的（如「题目下面那张图」）"},
                    "name": NAME}, ["look", "en"]),
    "listen": ({"target": {"type": "string", "description": "那条语音（语音消息、语音条）的编号"},
                "look": {"type": "string", "description": "没有编号时：是画面上哪一条语音（最下面张三发的那条语音）"},
                "name": NAME}, []),
    "chat_along": ({"how": {"type": "string", "description": "怎么聊：用户交代的聊什么、什么语气、什么时候停，照他的话写全"},
                    "style": {"type": "string", "enum": list(CHAT_STYLES),
                              "description": "可选，对话风格，按用户的意思选："
                              + "；".join(f"{k} = {v}" for k, v in CHAT_STYLES.items()) + "。普通聊天、拿不准就不写"},
                    "scene": {"type": "string",
                              "description": "对方是聊天机器人、这次要演角色时写：开场发给它的那段话，讲好你演谁、它演谁、"
                                             "什么场面、说话只说角色的话，最后请它答应；不说破你的目的。这段是对它说的：「我」是你，"
                                             "「你」是它；用户说「你演」的角色归你，写成「我演」，别派反。程序先发这段、"
                                             "等它接了再入戏，不占来回数。写它之前先在对方那儿开一个新对话，别接着旧的聊。跟真人聊、普通聊天不写"},
                    "rounds": {"type": "integer", "description": "最多发几句：用户说了聊几句就照他说的，没说不写"},
                    "minutes": {"type": "number", "description": "聊几分钟：用户说了聊多久就照他说的，没说不写。"
                                "程序计时，快到点会道别；换了人、问过用户再接着聊时照样写，时间接着算"},
                    "said": {"type": "string", "description": "用户让你直接跟对方聊的那句原话，照抄一段"}}, ["how", "said"]),
    "see_image": ({"captures": {"type": "array", "items": {"type": "string"},
                                "description": "要看的图的截图编号（用户发来的写在「附图：截图编号 …」里），几张一次写全"},
                   "ask": {"type": "string", "description": "要从图里看出什么（照用户的话问）；不写就说清是什么图、有什么"}},
                  ["captures"]),
    "glance": ({"program": {"type": "string", "description": "要看的程序，照「用户电脑上开着的程序」里的名字写"},
                "window": {"type": "string", "description": "可选：它开着好几个窗口时，要看的那个标题里的几个字"},
                "ask": {"type": "string", "description": "要从画面里看出什么（照用户的话问）"}},
               ["program"]),
    "choose_file": ({"path": {"type": "string",
                              "description": "要选的本机文件的完整路径，照给你的原样（从 / 开头），一个字不改不补"}}, ["path"]),
    "screenshot": ({"target": {"type": "string", "description": "要截的那一项的编号（一张图、一条消息）：用它自己的边框截，最准"},
                    "look": {"type": "string", "description": "没有编号时：要截的是画面上什么样的东西（第二条动态里的海边照片）；"
                                                               "只写那样东西本身，旁边的标题、说明不带。"
                                                               "从第几行到第几行、从哪句到哪句的一段不用它，"
                                                               "写 long 和 start、end"},
                    "long": {"type": "boolean",
                             "description": "滚着截成一张长图（一屏放不下的聊天、网页、列表）：顶栏、全部内容、底下的输入框都在"},
                    "start": {"type": "string",
                              "description": "long：从哪一句截起，照画面上的原字抄开头十几个字；只知道是第几行就写序号；"
                                             "还没滚到也行，程序上下都会找"},
                    "end": {"type": "string",
                            "description": "long：截到哪一句为止，照原字抄；不写就截到底。同一句话问过好几次时靠它认是哪一次"},
                    "whole": {"type": "boolean", "description": "long：从最上面截起（整个网页）"},
                    **SHOT_TO, "name": NAME}, []),
    "capture_desktop": ({"area": {"type": "string", "enum": ["screen", "window"],
                                  "description": "screen 用户的一整块屏（全屏、桌面）；window 一个窗口"},
                         "program": {"type": "string", "description": "window：哪个程序，照「用户电脑上开着的程序」里的名字写；"
                                                                      "用户说「这个窗口」「这个网页」就不写：你在操作窗口就截它，没有就截他眼前最前面的"},
                         "window": {"type": "string", "description": "那个程序开着好几个窗口时：窗口标题里的字"},
                         "look": {"type": "string",
                                  "description": "只要其中一块时：那一块是什么样的东西（右上角的验证码图、中间那张表格）"},
                         "display": {"type": "integer", "description": "screen：第几块屏，从左数，1 起；不写是鼠标在的那块"},
                         "delay": {"type": "number", "description": "几秒后再截（用户说了才写）"},
                         **SHOT_TO, "name": NAME}, ["area"]),
    "click_look": ({"look": {"type": "string", "description": "要点的是画面上什么样的东西：有汽车的图片、宫格图里的第三张"},
                    "name": NAME,
                    "task": {"type": "string",
                             "description": "画面上是一道要点图的题（依次点击某几个字 / 图标、选出所有…）："
                                            "把题目原文一字不改抄进来，不写 look；"
                                            "程序把题目和图一起交给看图的模型做、按顺序点完。"
                                            "要在一格一格的图里按一道题挑的（选出所有…）也这样写、加 all，"
                                            "程序按格子一次挑完、点完，换了新图的格子再挑，比一格一格按描述去找快得多"},
                    "looks": {"type": "array", "items": {"type": "string"},
                              "description": "依次点好几样时（点选验证：按顺序点足球、甜甜圈、蝴蝶）一次写全，"
                                             "按顺序点；不写 look"},
                    "all": {"type": "boolean", "description": "符合的全部都点（选图验证：选出所有有汽车的）；不写只点最像的一个"},
                    "cells": {"type": "array", "items": {"type": "integer"},
                              "description": "一格一格的画面里要点哪几格：格子号按行从左到右、从上到下数，1 开始"
                                             "（4×4 的第 3 行第 2 列是 10）；look 写格子所在的那一块（如「图片格子」）。"
                                             "一样东西跨了好几格（大图切成的格子）就这样按格子点，别按东西的某一部分去找"},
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
                   "restore": {"type": "boolean",
                               "description": "一张图切成格子、被打乱了（换了两块或好几块）要拼回原样：写 true，"
                                              "look 写拼图那一块，不写格子号；每块该在哪由程序比接缝算，一块块拖好"},
                   "path": {"type": "boolean", "description": "要沿着通道一路拖过去、中途不能碰墙（走迷宫、沿路拖到终点）："
                                                            "写 true，to_look 写终点；路由程序照画面找，不用自己看路线"},
                   "within": {"type": "string", "description": "可选，和 path 一起用：通道在画面哪一块（那个迷宫）"},
                   "around": {"type": "string", "description": "转到某个角度时：绕着转的中心（表盘中心、旋钮中心）"},
                   "angle": {"type": "number", "description": "和 around 一起用：转到几度，从正上方（12 点）顺时针数，0–360；"
                                                             "写了它就不写 to_look"}},
                  ["look"]),
    "sweep_look": ({"look": {"type": "string", "description": "按住滑的是画面上哪个东西：滑块、把手"},
                    "to_look": {"type": "string", "description": "滑轨的另一头（滑到底的地方）：滑轨最右端"},
                    "watch": {"type": "string", "description": "跟着滑块变的那块画面：圆形图片、里外两圈"},
                    "want": {"type": "string", "description": "滑到什么样算对，照题目说具体：图片转正（天在上、地在下）、"
                                                              "里圈和外圈对上拼成完整的图"}},
                   ["look", "to_look", "watch", "want"]),
    "hover": ({"target": STR, "look": {
        "type": "string", "description": "停上去才弹出数字的图表：不写 target，这里写是哪张图（标题、样子），"
                                         "程序从头到尾停一遍，把每一处的数都交回来"}}, []),
    "hover_look": ({"look": STR}, ["look"]),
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
    "type": ({"text": {"type": "string",
                       "description": "要打的字。验证码、取件码那种一格一个字的，点第一格、整串一次打完，不一格格点。"
                                      "用户让你跟对方连着聊天时不要一句句 type，用 chat_along"},
              "inputs": DICT, "append": {"type": "boolean"},
              "enter": {"type": "boolean", "description": "命令行里用：打完就按 Enter，等它出完、把结果带回来"},
              "watch": {"type": "string", "description": "命令行里和 enter 一起用：新内容里一出现这几个字就回来，不等它跑完"},
              "purpose": {"type": "string", "enum": ["publish", "talk"]}}, ["text"]),
    "press_key": ({"key": STR, "seconds": {"type": "number", "description": "按住几秒再松开（最多 10）；按一下不写"}}, ["key"]),
    "scroll": ({"direction": {"type": "string", "enum": ["up", "down", "left", "right"],
                              "description": "只为了截图就不用先滚：screenshot 写 long 和 start，程序自己去找"},
                "amount": {"type": "integer"}, "target": STR, "edge": {"type": "boolean"},
                "to": {"type": "number"}}, ["direction"]),
    "swipe": ({"direction": {"type": "string", "enum": ["up", "down", "left", "right"], "description": "手指往哪边走"},
               "from": {"type": "array", "items": {"type": "number"},
                        "description": "可选：从哪里起手 [x, y]，0–1000，按设备画面算"},
               "distance": {"type": "number", "description": "可选：划多远，0–1000，按设备画面的高（横着划按宽）算"}},
              ["direction"]),
    "gesture": ({"kind": {"type": "string", "enum": list(GESTURE_KINDS)},
                 "target": {"type": "string", "description": "在哪个东西上做（画面上的编号）；没有编号就写 at"},
                 "at": {"type": "array", "items": {"type": "number"},
                        "description": "[x, y]，0–1000，按设备画面算；都不写是画面正中"},
                 "to": {"type": "string",
                        "description": "hold_drag 拖到哪个东西上、hold_tap 另一根手指点哪个（编号）；没有编号就写 to_at"},
                 "to_at": {"type": "array", "items": {"type": "number"}, "description": "[x, y]，0–1000，按设备画面算"},
                 "scale": {"type": "number", "description": "pinch：大于 1 张开放大，小于 1 捏合缩小，如 2、0.5"},
                 "degrees": {"type": "number", "description": "rotate：转多少度，正数顺时针"},
                 "fingers": {"type": "integer", "description": "multi_swipe：几根手指，2 到 4"},
                 "direction": {"type": "string", "enum": ["up", "down", "left", "right"],
                               "description": "multi_swipe：手指往哪边走"},
                 "times": {"type": "integer", "description": "hold_tap：另一根手指点几下"}}, ["kind"]),
    "adjust_picker": ({"target": {"type": "string", "description": "滚轮上现在选中的那一项（画面上的编号）；没有编号就写 at"},
                       "at": {"type": "array", "items": {"type": "number"},
                              "description": "滚轮这一列选中的那一行在哪：[x, y]，0–1000，按设备画面算"},
                       "value": {"type": "string", "description": "要选的值，照滚轮上的写法，如「07」「12月」「上午」"}},
                      ["value"]),
    "device": ({"action": {"type": "string", "enum": list(DEVICE_ACTIONS)},
                "app": {"type": "string", "description": "应用的名字，open_app 必写"},
                "again": {"type": "boolean", "description": "open_app：关掉重开（只能是这次你自己打开的）。"
                                                            "页面卡住、一直说断网、点了重试也没用时写 true"}}, ["action"]),
    "wait": ({"seconds": {"type": "number"}, "until": STR}, []),
    "wait_for": ({"text": STR, "state": {"type": "string", "enum": ["visible", "hidden", "load", "enabled"],
                                         "description": "enabled：等灰的按钮能按（到点才开放、倒计时），text 写它的编号；"
                                                        "和 click 一起放进 steps，一能按就按"},
                  "seconds": {"type": "number"}}, []),
    "read_all": ({"direction": {"type": "string", "enum": ["down", "up"]}, "target": STR,
                  "picture": {"type": "boolean", "description": "控件里的字不全、和画面对不上时写 true：按画面截长图认字"},
                  "from": {"type": "string", "description": "可选：只读一段时，开头的标记（画面上会出现的字）。"
                                                           "读昨天的消息：{\"from\": \"昨天\", \"to\": \"今天\"}。"
                                                           "只要几点到几点的写钟点（12:00 和 18:00）：程序跳到那里，过了就停"},
                  "to": {"type": "string", "description": "可选：结尾的标记（如「今天」、某人的名字）；不写读到最后"},
                  "since": {"type": "string",
                            "description": "可选：只要这个时间以来的（「今天」「昨天」「3天」「本周」「12月1日」）；"
                                           "用户说最近几天就照写几天（最近七天写「7天」），别自己换算成日期："
                                           "程序认每条的时间，读到比它早的就停，不管画面上怎么写时间"},
                  "limit": {"type": "integer", "description": "可选：读够这么多条就停（「前 30 条评论」写 30）；不写读到头"},
                  "seconds": {"type": "number", "description": "可选：最多读多少秒，不写 600"},
                  "replies": {"type": ["string", "integer"],
                              "description": "可选：楼中楼（一条下面的回复）点不点开：none 不点；all 全点；"
                                             "数字 = 回复不超过这么多条的才点开；不写 20"},
                  "sort": {"type": "string", "description": "可选：读之前换成这个排序（页面上排序按钮的字，如「最新」「最热」）"},
                  "more": {"type": "boolean", "description": "可选：接着上次停下的地方往下读（读过的不再算），配 limit 用"}}, []),
    "scroll_to_item": ({"item": {"type": "string", "description": "那一条里原样出现的几个字（名字、开头几个字）"},
                        "nth": {"type": "integer", "description": "好几条都对得上时去第几条（从 1 数），不写去第一条"}},
                       ["item"]),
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
                                                 "或者用户给的网址"},
                       "name": {"type": "string", "description": "视频在网页上的标题（写在它上面或旁边的字），"
                                                                 "下好的视频用它当名字；不是视频不写"},
                       "more": {"type": "array", "description": "同一页还要下的，一次写全，不要一个一个来",
                                "items": {"type": "object", "properties": {"target": STR, "name": STR},
                                          "required": ["target"]}}}, ["target"]),
    "steps": ({"list": {"type": "array", "items": {"type": "object", "properties": {
        "tool": {"type": "string", "enum": sorted({*BATCH_TOOLS, *merged.IN_STEPS} - merged.HIDDEN)},
        "args": {"type": "object"}}, "required": ["tool", "args"]}},
        "repeat": {"type": "object", "description": "有规律的重复：{\"var\": \"n\", \"from\": 1, \"to\": 100}，list 只写一轮，"
                   "参数里的 {n} 每轮换成当前的数，程序按 n 依次展开"}},
        ["list"]),
    "save_workflow": ({}, []),
    "to_review": ({"to": STR, "text": STR, "said": STR, "why": STR, "workflow": STR,
                   "occasion": {"type": "string", "enum": ["chat", "group", "comment", "post", "moments"],
                                "description": "场合：私聊 / 群聊回消息不写；"
                                               "评论别人的内容 comment、发帖 post、发朋友圈 moments"},
                   "gist": {"type": "string",
                            "description": "评论、发帖、朋友圈：想表达的意思（一两句，不是成稿），程序按用户的人格写成稿"},
                   "direct": {"type": "boolean", "description": "发帖、朋友圈：用户就是在让你发到这个平台"
                                                                "（「把这个发到抖音」）写 true，写好直接发；"
                                                                "只让你写、想先看看的不写"},
                   "via": {"type": "string", "enum": ["phone", "computer"],
                           "description": "用户点名要用手机 / 平板发才写 phone，点名要用电脑、网页发才写 computer；"
                                          "没说就不写，程序自己定从哪发"},
                   "platform": {"type": "string", "description": "发到哪：微信朋友圈、小红书、微博……"},
                   "platforms": {"type": "array", "items": STR,
                                 "description": "用户要发到好几个平台、先给他看：全写在这里（不写 platform），"
                                                "程序按每个平台的写法各写一版，写完放一起问一次"},
                   "media": {"type": "array", "items": {"type": "object"},
                             "description": "发帖、朋友圈配的图 / 视频，每项 {capture: 截图编号}、{file: 本机完整路径}"
                                            " 或 {video: 视频页上的名字}（下载的、助手的录像、剪好的都找；"
                                            "几栏同名时加 from: 下载的 / 助手的录像 / 剪好的）；纯文字不写"},
                   "post": {"type": "object",
                            "description": "评论的是哪条：{read: 刚读到的第几条}，或 {who, text, time, images}"},
                   "at": {"type": "string", "description": "用户已经说了什么时候发（20:00 或完整时间）才写"},
                   "audience": {"type": "string", "description": "谁能看，用户说了才写：仅自己可见 / 部分人可见 / 公开…"}}, []),
    "mcp_call": ({"server": {"type": "string", "description": "MCP 清单里的服务器编号"},
                  "tool": {"type": "string", "description": "那个服务器的工具名（照清单原样写）"},
                  "args": {"type": "object", "description": "这个工具的参数，按清单里写的参数名填"}}, ["server", "tool"]),
    "run_agent": ({"task": {"type": "string", "description": "要它做的事：目标、用户的要求和限制、怎么算做好，"
                            "写全，它看不到这边的对话。"
                            "接着刚才的活说也写在这里。不写 = 接着等它手上的活"},
                   "folder": {"type": "string", "description": "在哪个文件夹里干，写完整路径（~ 开头也行）；接着刚才的活不用写"},
                   "agent": {"type": "string", "description": "派给谁，写清单里的名字；用户没点名就不写，用默认的"},
                   "images": {"type": "array", "items": {"type": "string"},
                              "description": "要它照着看的图（报错截图、设计稿）："
                                             "用户发来的写截图编号，本机的写完整路径；没有就不写"},
                   "fresh": {"type": "boolean", "description": "和上次在这个文件夹里派的活没关系、要它从头开始时写 true"},
                   "stop": {"type": "boolean", "description": "用户不要它干了：让它停下"}}, []),
    "app_query": ({"what": {"type": "string", "enum": list(APP_QUERIES)},
                   "name": {"type": "string", "description": "只要名字里带这些字的（如一部剧的名字），不写列全部"}},
                  ["what"]),
    "app_do": ({"action": STR, "args": {"type": "object", "description": "这一项要的参数：照加载了的用法写"},
                "more": {"type": "array", "items": {"type": "object", "properties": {"action": STR, "args": {"type": "object"}}},
                         "description": "接着一起做的几项（同样 {action, args}）：要做好几项时一次写完，不用一项问一次"},
                "answer": {"type": "string", "description": "改完要跟用户说的那一两句：意思明确、改完就算做完时写上，"
                           "改成了就当 finish，不用再问一次；还要接着做别的、或者要先看改的结果再说，就不写"}}, ["action"]),
    "ask_user": ({"question": STR, "about": STR,
                  "confirm": {"type": "string", "description": "删东西前确认：要删的是什么、删了会怎样"},
                  "secrets": {"type": "array", "items": {"type": "string", "enum": list(SECRET_KINDS)},
                              "description": "要用户的账号、密码才能往下做时写要哪几样：多一项「告诉你…，你来填」，"
                              "账号、验证码照原文给你，密码只拿到代号（{密码1}），type 写代号；不写在 question 里让用户直接打"},
                  "qr": {"type": "boolean", "description": "要登录、登录页上看得到登录二维码时写 true：程序把码截下来放在问题下面"
                         "（聊天软件里也发过去）给用户扫，盯着登录页（过期了自己点刷新），码不见了就当用户答了「扫码登录好了」；"
                         "同时带上 secrets / takeover 当扫不了时的备选"},
                  "takeover": {"type": "boolean", "description": "付款要用户自己来，写 true："
                               "第一项自动是「我来操作」（窗口交到用户屏幕上，他弄完交还给你），options 只写别的做法"},
                  "options": {"type": "array", "items": {"type": "object", "properties": {
                      "title": STR, "detail": STR,
                      "changes": {"type": "array", "items": STR, "description": "改设置时：这一项会改哪几条，如 [\"脾气 −2\"]"},
                      "recommend": {"type": "boolean", "description": "这一项明显比别的更可能才写 true；几项差不多就都不写"},
                      "preview": {"type": "string", "enum": list(choice.PREVIEWS),
                                  "description": "拿不准怎么排给用户看时：这一项是哪种排法，页面画个小示意图"}},
                                                         "required": ["title"]}},
                  "questions": QUESTIONS, "fields": input_form.FIELDS}, ["question"]),
    # edits 排最前：参数按这个顺序写，排在 result 后面时模型总是先把整篇重写一遍
    "finish": ({"edits": {"type": "array", "description": "只在交差被退回以后用：改原稿里的几处，写了它就不写 result",
                          "items": {"type": "object", "properties": {"old": STR, "new": STR}, "required": ["old", "new"]}},
                "result": STR, "sure": {"type": "boolean"},
                "attach": {"type": "string", "enum": ["found"],
                           "description": "found：把最近一次 find 找到的原文全部附在回答后面（程序贴，你不用抄）"},
                "files": FILES}, []),
    "fail": ({"reason": STR}, ["reason"]),
    "grid": ({"find": {"type": "array", "items": STR}}, ["find"]),
    "route": ({"to": STR, "me": STR, "avoid": {"type": "array", "items": STR}}, ["to"]),
    "walk": ({"dir": STR, "to": STR, "turn": STR, "max": {"type": "integer"}, "key": STR}, []),
    "play_game": ({"rounds": {"type": "integer"}}, []),
    "play_cards": ({"rounds": {"type": "integer"}, "game": STR,
                    "rules": {"type": "object", "description":
                              "程序不认得的牌才写：照画面上 / 网上的规则写一份。字段（都可选）：players、hand_size、"
                              "deck（整副牌的点数列表，3…10，J=11 Q=12 K=13 A=14 2=15 小王=16 大王=17）、"
                              "kinds（single pair triple triple_single triple_pair straight pair_chain plane "
                              "plane_singles plane_pairs four_two_singles four_two_pairs bomb rocket 里能出的）、"
                              "straight_min、pair_chain_min、must_beat（压得过必须压）、team_of_first（一个打两个）、"
                              "note（一句话说规则）"}}, []),
    "video_brief": ({"path": STR, "again": {"type": "boolean", "description": "用户明说要重新分析：重切分镜、重转文字"}},
                    ["path"]),
    "video_edit": ({"path": STR,
                    "cuts": {"type": "array", "items": {"type": "array", "items": STR, "minItems": 2, "maxItems": 2},
                             "description": "要扔掉的几段，剩下的留着（「剪掉」「不要」「去掉」）；"
                                            "「剪下来」「单独剪出来」是只留那段，写 what / clip，不写这里。"
                                            "每段 [开始, 结束]：时间写秒数或 \"1:20\"，"
                                            "剪到结尾结束写 \"end\"，从开头剪开始写 0"},
                    "only": {"type": "boolean", "description": "只剪 cuts 这几段、别的不动（默认）；"
                                                               "用户同时要自动精剪写 false"},
                    "what": {**STR, "description": "把一段剪下来：这段的内容是什么，用画面上、操作里看得到的叫法"
                                                   "（用户说错字时写对的名字）；用户直接给了时间就不写"},
                    "clip": {"type": "array", "items": {"type": "array", "items": STR, "minItems": 2, "maxItems": 2},
                             "description": "要留下的几段，别的都不要（用户直接给了时间，或 video_find 给的时间），"
                                            "每段 [开始, 结束]；照原样写，多留的写 pad，不加进来"},
                    "clips": {"type": "array", "description": "几段各剪成一条视频：每条 what（这段的内容，也是成片的名字）"
                                                              "和 clip；写了 clips 外面就不写 what / clip",
                              "items": {"type": "object", "properties": {
                                  "what": STR, "pad_before": STR, "pad_after": STR, "target": STR,
                                  "clip": {"type": "array", "items": {"type": "array", "items": STR,
                                                                      "minItems": 2, "maxItems": 2}}}}},
                    "pad_before": {**STR, "description": "用户要这段前面多留几秒（秒数）；没说不写"},
                    "pad_after": {**STR, "description": "用户要这段后面多留几秒（秒数）；没说不写"},
                    "target": {**STR, "description": "和 what / clip 一起写：成片总长，那段前后补到这么长。"
                                                     "单独写：用户要把视频压到多长（如 \"5分钟\"、\"300\"）：自动精剪后还长，"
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
    "find_app": ({"name": STR}, ["name"]),
    "install_app": ({"app": STR, "package": STR, "url": STR, "path": STR, "device": STR,
                     "unverified_ok": {"type": "boolean"}}, ["app", "package"]),
    "to_tablet": ({"path": {"type": "string", "description": "要放进平板相册的本机文件完整路径（从 / 开头）"},
                   "text": {"type": "string", "description": "可选：要配的字，放进剪贴板让用户在平板上粘贴"},
                   "device": {"type": "string",
                              "description": "可选：接着好几台时放进哪台，写它的叫法，如「平板（vivo Pad3 Pro）」"}},
                  ["path"]),
    "subtitle_stack": ({"video": STR, "from": STR, "to": STR, "said": STR, "save": {"type": "boolean"}}, []),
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
    "use_skill": ({"name": {"type": "string", "description": "技能目录里的英文名，或 app.类名（软件操作）"}}, ["name"]),
    "show": ({"kind": {"type": "string", "enum": list(SHOW_KINDS)}, "files": FILES, "title": STR, "video": STR,
              "blocks": {"type": "array", "items": blocks.BLOCK,
                         "description": "kind=blocks：用积木自己搭卡片（怎么排、放什么都由你挑）"},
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
              "answer": {"type": "string", "description": "给用户的最后回答（一两句）：写了就当 finish，这件事到此做完"}},
             ["kind"]),
    "web_search": ({"query": {"type": "string", "description": "要搜的词：只写要查的东西，不带用户的名字、聊天内容这类个人信息"},
                    "queries": {"type": "array", "items": STR,
                                "description": f"一起搜的别的词（一共最多 {QUERIES_MAX} 个，同时搜）：换个说法、中英文各一种，"
                                               "或者几样东西各写一个：要查几样就一次写全，别一样一样分几次搜。"
                                               "查规定、参数、能不能、安不安全的，带一个直接找原始出处的（说明书、条文、官方公告）"},
                    "fresh": {"type": "boolean",
                              "description": "要查的事会不会随时间变：价格、现任、版本、排名、政策、行情、近况这类写 true，"
                                             "程序先给新的、标出旧的，搜索词里别加年份（加了多半搜到标题凑年份的），"
                                             "有官方网站的把官网的名字写进一个词；历史、原理、作品内容这类不变的写 false"},
                    "shows": {"type": "array", "items": STR,
                              "description": "问剧、动漫、综艺更新到第几集时写片名：直接看各家视频网站现在写的集数"},
                    "allowed_domains": {"type": "array", "items": STR}, "blocked_domains": {"type": "array", "items": STR}},
                   ["query", "fresh"]),
    "web_fetch": ({"url": {"type": "string",
                           "description": "搜到的、用户给的网址；确实知道官网那一页的网址（下载页、更新日志、文档）也直接写"},
                   "urls": {"type": "array", "items": STR,
                            "description": f"要看好几个网页就都写在这里，同时读，一次最多 {PAGES_AT_ONCE} 个"},
                   "focus": {"type": "string", "description": "这次在网页里要找什么（一句话）：只交回和它相关的段落"}},
                  []),
    "web_list": ({"url": {"type": "string", "description": "用户给的、搜到的、或前面抓到 / 读到的网址"},
                  "pages": {"type": "integer", "description": f"从这一页起往后抓几页，默认 1；超过 {LIST_PAGES} 页转成后台任务、"
                                                             "抓完存成表格；-1 = 抓到最后一页"},
                  "save": {"type": "boolean", "description": "用户要表格、要文件、要存下来时写 true：程序把全部条目分好列"
                                                             "存进「下载」文件夹，不用你抄"}}, ["url"]),
    "list_files": ({"path": {"type": "string", "description": "文件夹的完整路径"},
                    "pattern": {"type": "string", "description": "只要符合的（glob，如 *.json；**/*.srt 连子文件夹一起找）"}},
                   ["path"]),
    "read_file": ({"path": {"type": "string", "description": "文件的完整路径；写文件夹就列出里面有什么"},
                   "find": {"type": "string", "description": "不知道文件在哪时写这个、不写 path：名字里的字，或者从哪来的"
                                                             "（微信、QQ、抖音、小红书、下载、截图……）。只想看某处最近收到什么，就只写来源；名字里的字都要对上"},
                   "kind": {"type": "string",
                            "enum": ["PPT", "Word", "表格", "PDF", "文档", "图片", "视频", "音频", "压缩包", "安装包"],
                            "description": "找文件时只要哪一种；说了格式就写格式，不写「文档」"},
                   "days": {"type": "integer", "description": "找文件时只要最近几天的（刚才、今天写 1）；用户没说时间就不写"},
                   "where": {"type": "string", "enum": ["电脑", "手机"],
                             "description": "用户说了、或听得出文件在哪边就写，先只找那边；听不出来不写，两边一起找，不用先问"},
                   "paths": {"type": "array", "items": STR,
                             "description": f"要读好几个文件（几张发票、几份简历）时写这个，一次读完，最多 {FILES_AT_ONCE} 个"},
                   "pattern": {"type": "string",
                               "description": "列文件夹时只要符合的（glob，如 *.json；**/*.srt 连子文件夹一起找）"},
                   "from": {"type": "integer", "description": "从第几行起，不写从头"},
                   "lines": {"type": "integer", "description": "读几行，不写读一页"},
                   "ask": {"type": "string", "description": "图片文件：要看出什么"}}, []),
    "save_file": ({"name": {"type": "string", "description": "文件名带后缀：.docx（Word）/ .xlsx（Excel）/ .csv / .txt / .md，"
                                                             "字幕 .srt、日历 .ics、单个文件的小脚本 .py 这类纯文字的也行"},
                   "folder": {"type": "string",
                              "description": "存到哪个文件夹（完整路径），没有会新建；用户没说就不写，存到「下载」"},
                   "text": {"type": "string", "description": "正文，Markdown 写法（# 标题、- 列表、**粗体**、| 表格 |），"
                                                             "存成 Word 时变成真的标题、列表、表格；"
                                                             "信、通知的落款靠右写 <p align=right>…</p>"},
                   "rows": {"type": "array", "items": {"type": "array", "items": STR},
                            "description": "Excel、csv 的格子：一行一个数组，第一行是列名；要算的先算好填数"},
                   "from": {"type": "string", "description": "照哪份文件改（完整路径，Word、Excel、PPT、纯文字）："
                                                             "只换 replace 里的字，"
                                                             "排版、表格、图片都不动。写了它就不写 text、rows"},
                   "replace": {"type": "array", "items": {"type": "object", "properties": {"old": STR, "new": STR},
                                                          "required": ["old", "new"]},
                               "description": "每一处都换：old 照文件里抄"},
                   "shift": {"type": "array", "items": {"type": "object", "required": ["by"], "properties": {
                       "from": STR, "to": STR, "by": {"type": "number"}}},
                             "description": "from 是字幕时，挪时间不自己逐条写，写它就行：by 挪几秒（正的往后，负的往前），"
                                            "from / to 从哪到哪（0:10:00），不写就是整份"}}, []),
    "convert_files": ({"files": {"type": "array", "items": STR, "description": "用哪些文件（完整路径），按要的先后顺序写"},
                       "name": {"type": "string", "description": "做成的文件名，带后缀：.pdf / .jpg / .png / .webp；"
                                                                 ".mp3 / .m4a / .wav 是把视频、录音的声音存出来；"
                                                                 ".zip 是打包；解压 zip 不写"},
                       "columns": {"type": "integer", "description": "几张图拼成一张时写：一行放几张"},
                       "mark": {"type": "string", "description": "给图加斜着铺满的半透明水印：写什么字"},
                       "folder": {"type": "string", "description": "存到哪个文件夹；不写就和原来的放一起"},
                       "pages": {"type": "string", "description": "只要 PDF 的哪几页：3-5 或 1,3,8"},
                       "width": {"type": "integer", "description": "宽几像素；只写宽或只写高就按比例缩"},
                       "height": {"type": "integer"},
                       "max_kb": {"type": "number", "description": "图片不超过多少 KB（1 MB 写 1024）"}}, ["files"]),
    "move_files": ({"folder": {"type": "string", "description": "在哪个文件夹里整理（完整路径）"},
                    "moves": {"type": "array", "description": "要动的文件一次写全",
                              "items": {"type": "object", "properties": {
                                  "from": {"type": "string", "description": "现在的名字（相对 folder）"},
                                  "to": {"type": "string",
                                         "description": "新的名字（相对 folder），带文件夹就是搬过去：图片/a.jpg"}},
                                  "required": ["from", "to"]}}}, ["folder", "moves"]),
    "read_result": ({"id": {"type": "integer", "description": "结果编号（#后面的数）"},
                     "from": {"type": "integer", "description": "从第几个字起，不写从头"}}, ["id"]),
    "net_list": ({"site": STR, "kinds": {"type": "array", "items": STR}, "contents": {"type": "array", "items": STR},
                  "text": STR, "scopes": {"type": "array", "items": STR}, "minutes": {"type": "number"},
                  "status_from": {"type": "integer"}, "status_to": {"type": "integer"}, "errors": {"type": "boolean"}}, []),
    "net_get": ({"id": STR, "part": {"type": "string", "enum": ["body", "headers", "request", "items"]}}, ["id"]),
    "net_save": ({"id": STR}, ["id"]),
    "click_capture": ({"target": STR, "wait": {"type": "number"}}, ["target"]),
    "net_more": ({"id": STR, "pages": {"type": "integer"}, "limit": {"type": "integer"}}, ["id"]),
    "net_replay": ({"id": STR, "name": STR, "fields": {"type": "object"}, "body": STR, "url": STR, "method": STR,
                    "headers": {"type": "object"}, "save_as": STR, "send": {"type": "boolean"}}, []),
    "calc": ({"file": {"type": "string", "description": "表格文件（.xlsx、.csv、.json 导出的记录）的完整路径，"
                                                             "屏幕上那张表、那一列写「画面」："
                                                             "程序照着筛、分组、合计"},
              "of": {"type": "string", "description": "file：合计哪一列，几列用顿号隔开；不写只数行数"},
              "by": {"type": "string", "description": "file：按哪一列分组；日期合并写「日期:月」，也能写 年 / 季度 / 周"},
              "across": {"type": "string", "description": "file：横着再按哪一列分，做成行 × 列的汇总表（写法同 by）"},
              "save": {"type": "string", "description": "file：直接存成这个文件（完整路径，.xlsx / .csv）；"
                                                             "不写 by 就存整张表（写了 where 是筛出来的行）"},
              "where": {"type": "array", "description": "file：只要符合的行，每项 col 加 is / has（含）/ not / "
                                                         "lacks（不含）/ min / max（日期也行，写列名就是拿那一列比）",
                        "items": {"type": "object",
                                  "properties": dict.fromkeys(("col", "is", "has", "not", "lacks", "min", "max"), STR),
                                  "required": ["col"]}},
              "add": {"type": "string", "description": "file：先多算出一列再筛、再排，写「新列名=算式」，算式里用列名"},
              "sheet": {"type": "string", "description": "file：哪张工作表，不写是第一张"},
              "expr": STR, "exprs": {"type": "array", "items": {"type": "object", "properties": {"name": STR, "expr": STR},
                                                                "required": ["name", "expr"]}},
              "bills": {"type": "array", "description": "几个人分摊、垫付、结清：每笔开销一项，不用 exprs",
                        "items": {"type": "object", "properties": {
                            "payer": {"type": "string", "description": "掏钱的人名，不是买了什么"},
                            "amount": {"type": "string", "description": "多少钱，退款写负数"},
                            "for": {"type": "string", "description": "这笔由哪些人分担（掏钱的自己也分担就要写上）：小李、小王；"
                                                                    "份数不一样写 小李*2、小王"}},
                                  "required": ["payer", "amount", "for"]}},
              "numbers": {"type": "array", "items": {"type": "number"}},
              "given": {"type": "array", "items": {"type": "object", "properties": {"name": STR, "value": STR, "from": STR},
                                                   "required": ["name", "value", "from"]}},
              "op": {"type": "string", "enum": ["sum", "min", "max", "top", "band"]}, "count": {"type": "integer"},
              "bands": {"type": "array", "items": {"type": "object", "properties": {
                  "name": STR, "from": {"type": "number"}, "to": {"type": "number"}}, "required": ["name"]}},
              "items": {"type": "array", "description": "没有 file 时才写；有 file 程序自己读每一行，不要抄",
                        "items": {"type": "object", "properties": {"name": STR, "value": STR},
                                  "required": ["name", "value"]}}}, []),
}


def first_sentence(text: str) -> str:
    """技能工具的第一句（做什么）：完整用法在加载了技能以后的「这一类还能用的工具」里。"""
    return re.split(r"[：。]", text, maxsplit=1)[0][:60]


# 本事里的工具（SKILL_TOOLS）不各占一份定义，都从这一个入口调：开头那段短一截，没命中缓存时少读几千词元。
# 用法在加载那项本事时才给全，定义里只列名字和一句说明。
SKILL_TOOL = "skill_tool"


def unwrapped(raw: dict) -> dict:
    """从入口调的（tool=skill_tool, args={tool, args}）还原成直接调那个工具，后面的检查和执行只认真名。"""
    if raw.get("tool") != SKILL_TOOL or not isinstance(raw.get("args"), dict):
        return raw
    outer = dict(raw["args"])
    name, inner = outer.pop("tool", ""), outer.pop("args", None)
    # 参数有时写在 args 外面：一起收进来，里层的为准
    return {**raw, "tool": str(name), "args": {**outer, **(inner if isinstance(inner, dict) else {})}}


def _skill_tool_spec(shared: dict) -> dict:
    lines = "\n".join(f"- {n}：{first_sentence(text)}" for n, text in SKILL_TOOLS.items())
    return {"type": "function", "function": {"name": SKILL_TOOL, "description": (
        "调一项本事里的工具：先用 use_skill 加载那项本事，再照它给的用法写 `tool`（工具名）和 `args`（它的参数）。有这些：\n"
        + lines), "parameters": {"type": "object", "properties": {
            **shared, "tool": {"type": "string", "enum": list(SKILL_TOOLS)}, "args": {"type": "object"}},
            "required": ["think", "part_done", "tool", "args"]}}}


def tool_specs(s: Situation) -> list[dict]:
    """全部工具，每一步都一样（顺序、字段都不变）：模型服务把工具定义排在提示词最前面，这一步多一个、少一个，
    后面两万多字的前缀缓存就全废了，要重读二三十秒。这一步能不能用某个工具由 check 拦（技能没加载、后台任务在跑），
    给模型看的说明在提示词和这一步的消息里。每个都要带 think（给用户看的一句话）。"""
    params = merged.offered(PARAMS)
    names = [t for t in params if t not in SKILL_TOOLS and (t != "use_skill" or s.catalog)]  # 技能目录每次都一样：有就一直有
    out = []
    # think / note / reply / goal 怎么写在提示词里讲过一遍：每个工具都重复一遍说明太占地方
    talk = {"reply": {"type": "string"}, "goal": {"type": "string"}, "task_title": {"type": "string"},
            "strategy": {"type": "string"},
            "deviates": {"type": "boolean"},
            "parts": {"type": "array", "items": {"type": "string"}}, "part_done": {"type": "array", "items": {"type": "integer"}},
            "facts": {"type": "array", "items": {"type": "object"}}}  # 每条写哪几样在提示词里
    shared = {"think": {"type": "string"}, "note": {"type": "string"}, **talk}
    for name in names:
        props, required = params[name]
        desc = USE_SKILL if name == "use_skill" else f"见提示词「工具」一节的 `{name}`"
        out.append({"type": "function", "function": {"name": name, "description": desc, "parameters": {
            "type": "object", "properties": {**shared, **props},
            "required": ["think", "part_done", *required]}}})  # part_done 可以不填时模型几乎从不填
    out.append(_skill_tool_spec(shared))
    return out
