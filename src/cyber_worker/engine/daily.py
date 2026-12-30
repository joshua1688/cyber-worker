"""每日小任务（daily quests）：任务库按重要程度排，每天挑三个，位置固定、内容每天换。纯逻辑，不碰网络和助手。

三个位置：第 1 个生活省心（追更、签到、抢券……），第 2 个视频和发布，第 3 个上班和跑腿（待办、表格、手机上的事……；
给本项目点赞没做成过时每天第一批都有，换一批按概率再出，做成一次就不再出）。只放普通人常用、又是这个项目拿手的，做不稳的不放。
标题写得抓人（好处、悬念），但点了真能兑现；挑几部片这类没吸引力的不放。要手机 / 平板的（device）没连也出，
文案里写 {设备}，看的时候换成现在连着的那种（连平板就写平板）。
换一批：没在做的都换（做完的也换走，今天不再出）；今天全轮过一遍以后，先出隔得最久的（LRU）。
同一天结果固定；出过的隔几天（gap）才再出，追更隔得短、每次换片名。条件不满足（needs）的不出。
照人格推荐（daily_audience）：不合适的不出，没出过的里对胃口的先出。
点一下就做的（ask=False）不发消息、不评论、不花钱、不删东西；要往外发的（发平台、代聊）都由用户补全那句话，
话里写明先给他看、他点了才发（tests/test_daily.py 守着）。例外只有给本项目点赞。
"""

from __future__ import annotations

import datetime
import random
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from cyber_worker.engine.daily_audience import Audience, fits, score
from cyber_worker.engine.device_apps import install_hint, missing

SLOTS = 3
TODO, DOING, DONE = "todo", "doing", "done"
GAP = 4            # 出过的隔几天再出
NAME_GAP = 7       # 同一个片名隔几天再出
JUDGE_WAIT = 180   # 秒：交差后等「真做成没有」的判定，过了还没有就当没做成，能再点
NAME_MAX = 12      # 片名太长一行放不下，不用
KEEP_SHOWN = 60    # 天：出过的记录留多久


@dataclass(frozen=True)
class Task:
    id: str
    slot: int
    icon: str
    title: str   # {片名} 换成片名，{设备} 换成连着的是手机还是平板
    hint: str
    say: str     # 给助手的那句话；ask 的是放进输入框的开头，用户接着贴链接、写名字
    ask: bool = False
    kinds: tuple[str, ...] = ()  # 片名从哪几类里挑（Facts.hot 的键）；空 = 不用片名
    gap: int = GAP               # 隔几天再出
    needs: frozenset[str] = frozenset()
    tools: frozenset[str] = frozenset()  # ask 的：用户改了开头那句，用了这些工具也算做了这件
    workflow: str = ""               # 照这个存好的工作流做，不经过模型
    once: bool = False           # 做成一次就不再出
    device: bool = False         # 要手机 / 平板：没连也出，点了先提醒连接
    chance: float = 0.0          # 换一批时按这个概率出，可以重复，不参加轮换；0 = 照常轮换


ONLY_LOOK = "只查，不下载。"
TASKS: tuple[Task, ...] = (
    Task("following", 0, "tv", "你追的剧，一键全网查更新", "谁更了一眼看到，不用挨个翻",
         "查一下我在追的这几部更新到第几集了：{在追}。哪部有新的先说哪部。只查，不下载。",
         needs=frozenset({"following"})),
    Task("meals", 0, "list", "今晚吃啥？一键治好选择困难", "3 个家常菜，做法用料全写好",
         "今晚吃什么？帮我挑 3 个好做又好吃的家常菜，说说要准备什么、怎么做。"),
    Task("ex", 0, "chat", "前任发来「在吗」，我替你回", "高冷、阴阳、发疯，各来一版",
         "前任突然找我，帮我想几句回复让我挑：高冷的、阴阳怪气的、发疯的各来两句，要好笑、要解气，"
         "只写给我看（把对方说的话贴在后面）：",
         ask=True),
    Task("trending", 0, "fire", "全网吵翻了！一次全看懂", "5 件大事，讲清来龙去脉",
         "看看今天的热搜榜，挑 5 条大家最关心的，每条用一两句话讲清楚是怎么回事。只查，不下载。"),
    Task("fine", 0, "chat", "女朋友说「没事」，到底啥事", "贴上原话，教你满分回答",
         "女朋友说了这句话，帮我猜猜她到底在气什么，最可能的排前面，再教我怎么回、哪几句千万别说，"
         "要好笑也要真管用（把她的原话和前面发生的事贴在后面）：",
         ask=True),
    Task("cart", 0, "tag", "购物清单丢来，一键省到底", "每样在哪买最便宜，直接告诉你",
         "帮我比比价，下面每样东西在哪家买最便宜、一共能省多少，只比价不下单：",
         ask=True, tools=frozenset({"web_search"})),
    Task("update", 0, "tv", "《{片名}》更新没？全网速查", "最新一集讲了啥，一起告诉你",
         "查一下《{片名}》现在更新到第几集了，最新一集大概讲了什么、下一集什么时候出。只查，不下载。"
         "讲完顺带问我一句：以后更新了要不要告诉我。",
         kinds=("updating",), gap=2, needs=frozenset({"not_following"})),
    Task("dupe", 0, "tag", "明星同款太贵？一键找平替", "说个款式，便宜又像的全找来",
         "帮我找这件明星同款的平替：上网找 5 个便宜又像的，列出价格、哪里像哪里不像、链接，"
         "只比价不下单（写清是谁穿的哪件，或者写款式）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("parents", 0, "chat", "家长群炸了？一键挑出作业", "要交什么、哪天截止，全列好",
         "看看这个家长群从昨天到现在的消息，把作业、要交的东西、截止时间挑出来列成清单，只看不说话（在哪个软件、"
         "群叫什么）：",
         ask=True, tools=frozenset({"read_all"})),
    Task("fortune", 0, "star", "赛博算命：今日宜躺平忌上班", "一本正经胡说，专治不开心",
         "给我算一卦今天的运势，一本正经地胡说八道：宜什么、忌什么、幸运物、贵人是谁，再送一句毒鸡汤，要好笑，"
         "别写成真的算命。"),
    Task("match", 0, "fire", "今晚有啥球赛？看点全划好", "几点、谁打谁，一个不漏",
         "查一下今天和今晚有哪些值得看的球赛：几点开始、谁打谁、在哪看，每场一句话说清看点。只查，不下载。",
         tools=frozenset({"web_search"})),
    Task("gym", 0, "fire", "健身小白逆袭！计划拿走", "练啥、几组、吃啥，全排好",
         "给我做一份 4 周健身计划：每周练几天、每天练什么、几组几个、怎么一点点加重，再说怎么吃，"
         "动作要领和容易受伤的地方也说清；有伤病就提醒我先问医生（写身高体重、在家练还是去健身房、"
         "想增肌还是减脂）：",
         ask=True),
    Task("steam", 0, "tag", "喜加一！今天白送啥游戏", "免费的、史低的，一次看全",
         "查一下现在有哪些正版游戏在限时免费领、哪些好游戏正在打折：写清在哪个平台、原价多少、现在多少、"
         "什么时候截止。只查，不下载。",
         tools=frozenset({"web_search"})),
    Task("muscle", 0, "list", "练了没长肉？增肌餐来了", "便宜管饱，食堂也能吃",
         "给我排 7 天增肌餐：每天吃什么、大概多少蛋白质、花多少钱，便宜好做，食堂和外卖也能照着吃（写身高体重、"
         "一周练几次、一天预算）：",
         ask=True),
    Task("bili", 0, "fire", "全B站看疯了的 5 个视频", "带链接，点开就看",
         "看看B站热门，挑 5 个现在最火的视频，每个说说讲什么、多少播放，带上链接。只查，不下载。"),
    Task("sucker", 0, "tag", "大冤种鉴定：这钱花得值吗", "买了啥报上来，看你冤到几级",
         "给我做个大冤种鉴定：查查这东西一般卖多少钱，看我买贵了没有，给个冤种等级，再毒舌点评几句（买了什么、"
         "花了多少钱）：",
         ask=True),
    Task("gift", 0, "gift", "直男救星：礼物送啥不踩雷", "报个预算，挑 5 个她真喜欢的",
         "帮我挑礼物：上网看看大家真心推荐的，给我 5 个不踩雷的，写清价格和为什么送这个，再说哪些千万别送，"
         "只比价不下单（送给谁、什么日子、预算多少）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("weekend", 0, "map", "周末去哪浪？一键全安排好", "路线、吃饭、花费全搞定",
         "帮我排一天周末出去玩的行程，去哪、怎么走、在哪吃饭、大概花多少钱（在哪个城市、几个人去）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("date", 0, "map", "第一次约会，别再聊天气了", "去哪、聊啥、穿啥，全安排",
         "帮我安排第一次约会：去哪、几点、穿什么、聊什么不冷场、哪些话别说，再备一个下雨的方案（在哪个城市、"
         "她喜欢什么、预算多少）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("pc", 0, "tag", "装机党速进：配一套不挨宰", "报个预算，一分钱不多花",
         "帮我配一台电脑：上网查现在的价格，列出每样配件、多少钱、为什么选它，哪里能省、哪里别省，"
         "只比价不下单（预算多少、拿来干什么）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("notify", 0, "bell", "追剧神器：更新当晚就喊你", "每晚替你查，有新集才说",
         "加一个定时：每天晚上 8 点查一下我在追的这几部有没有更新：{在追}。有新的一集就告诉我，没有就不用说。"
         "只查，不下载。",
         once=True, needs=frozenset({"following"})),
    Task("judge", 0, "news", "赛博判官：你俩吵，我来断案", "贴上聊天记录，当场写判决书",
         "你来当判官，看看这场吵架谁更有理，写一份搞笑的判决书：案情、谁错在哪、"
         "怎么罚（把吵架的聊天记录或者经过贴在后面）：",
         ask=True),
    Task("makeup", 0, "star", "今天这妆好不好看？速来看", "化完拍一张，哪里要补直接说",
         "看看我今天的妆：哪里最好看、哪里要补、两分钟怎么补，只说妆不说长相。（照片拖进来，或者点加号选，"
         "再写去什么场合）：",
         ask=True),
    Task("outfit", 0, "tag", "两套穿哪套？出门前问我", "都拍来，帮你选一套不纠结",
         "这两套衣服我穿哪套？直接选一套，说为什么，再说鞋和包怎么配。（照片拖进来，或者点加号选，"
         "再写去什么场合）：",
         ask=True),
    Task("datelook", 0, "eye", "去见他，穿这身行不行", "拍一张，见面前最后把个关",
         "我要去约会，看看我穿这身行不行：给人什么感觉、出门前改哪一处最加分。（照片拖进来，或者点加号选，"
         "再写去哪约会）：",
         ask=True),
    Task("diet", 0, "list", "不饿肚子也能瘦！计划拿走", "吃啥、动多少，7 天排满",
         "给我做一份 7 天减脂计划：每天三餐吃什么、动多久，不挨饿、不节食、一周最多瘦一斤左右，"
         "外卖和食堂也能照着吃；有慢性病、怀孕就提醒我先问医生（写身高体重、想瘦多少、平时几点上下班）：",
         ask=True),
    Task("milktea", 0, "bulb", "这杯奶茶，等于几碗米饭", "报个名字，再教你怎么点",
         "算算这杯奶茶大概多少热量、多少糖，等于几碗米饭、要走多少步，再教我怎么点又好喝又少糖，"
         "查不到准数就说是估的（写哪家的哪一款、什么甜度）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("bestie", 0, "map", "闺蜜局去哪？拍照吃喝全包", "去哪、吃啥、咋拍，排满一天",
         "帮我安排一天闺蜜聚会：去哪玩、吃什么、哪里拍照好看、大概花多少钱，按时间排好，"
         "再备一个下雨的方案（写哪个城市、几个人、预算）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("skincare", 0, "tag", "护肤品别瞎买！一键扒成分", "报个名字，值不值直接说",
         "查查这个护肤品值不值得买：主要成分是干什么的、适合什么皮肤、大家真实的好评和差评，有没有更便宜的替代，"
         "有出处的才说（写产品名和你的肤质）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("gossip", 0, "fire", "谁又塌房了？娱乐圈瓜管饱", "谁官宣、谁翻车，一次说清",
         "看看今天娱乐圈的热搜，挑 5 条最大的，每条讲清楚来龙去脉，证实了的和没证实的分开说。只查，不下载。",
         tools=frozenset({"web_search"})),
    Task("zodiac", 0, "star", "星座配对：他跟你能成吗", "一本正经瞎算，图个开心",
         "给我俩算算星座配不配：合拍的、要吵架的、谁先低头，写得有趣一点，图个开心，别当真（写两个人的星座）：",
         ask=True),
    Task("checkin", 0, "gift", "躺着领奖励！签到全自动", "天天自动到手，不花一分钱",
         "加一个定时，每天早上 9 点帮我签到领奖励，只领不花钱（在哪个软件或网站）：",
         ask=True),
    Task("rush", 0, "clock", "手慢党逆袭！抢券换我来冲", "提前蹲好，到点迅速下手",
         "加一个定时，到点帮我去抢，只领不花钱（抢什么、在哪里、几点开始）：",
         ask=True),
    Task("spend", 0, "tag", "这个月钱去哪了？一键破案", "翻翻微信账单，揪出败家元凶",
         "在{设备}上打开微信的账单，看看这个月花了多少、都花在哪，按吃喝、购物、出行这些分好类，"
         "揪出花得最冤的 3 笔，毒舌点评几句。只看，不转账、不付钱；要输密码就停下来让我来。",
         tools=frozenset({"read_all"}), device=True),
    Task("bargain", 0, "tag", "闲鱼捡漏！手慢就被抢走了", "报个想要的，5 个真便宜挑给你",
         "在{设备}上打开闲鱼帮我捡漏：找 5 个又便宜又靠谱的，写清多少钱、比全新的省多少、成色怎么样、卖家信用好不好，"
         "便宜得不对劲的标出来，说说可能坑在哪，最后告诉我最值得要哪个、能砍到多少。只比价不下单，"
         "不找卖家聊（想要什么、预算多少）：",
         ask=True, tools=frozenset({"swipe", "scroll"}), device=True),
    Task("train", 0, "map", "回家的票还有吗？我去盯", "哪趟有票、多少钱，全列好",
         "在{设备}上打开铁路 12306，查查这趟的余票：哪几趟还有票、几点开几点到、多少钱，挑 3 趟最合适的，"
         "只查不买（从哪到哪、哪天走）：",
         ask=True, device=True),
    Task("takeout", 0, "gift", "外卖翻半小时？闭眼听我的", "报个预算，3 家直接抄",
         "在{设备}上打开外卖软件，按我的要求挑 3 家：吃什么、到手多少钱、多久送到、为什么选它，"
         "只挑不买（用哪个软件、预算多少、不吃什么）：",
         ask=True, device=True),
    Task("holiday", 0, "clock", "请 3 天能休 9 天？表拿走", "接下来的假，怎么拼最划算",
         "上网查国家公布的放假安排，给我排一份接下来一年的拼假表：哪几天请假最划算、请几天能连休几天、哪天要补班，"
         "按划算的排前面；还没公布的说明白，别自己猜。",
         tools=frozenset({"web_search"})),
    Task("symptom", 0, "alert", "身上不舒服？该挂哪个科", "要不要马上去，先给你说清",
         "我身体不舒服，帮我看看该挂什么科、要不要马上去：有危险的情况先说，该打 120 就直说；再上网查查附近哪几家医院看这个"
         "合适，去之前要准备什么、要不要空腹。有出处的才说，不替医生下结论，不乱开药（写哪里不舒服、多久了、多大、"
         "在哪个城市）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("hospital", 0, "map", "这病去哪家医院最靠谱？", "谁家最拿手，绕开坑人的广告",
         "上网查查看这个病去哪家医院好：先看公立三甲和这个科的权威排名，挑 3 家，说清强在哪、离我远不远、好不好挂号、"
         "医保能不能报，广告和竞价排名的不算，每条写出处；本地看不了的再说去哪个城市（写什么病、在哪个城市）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("birth", 0, "gift", "生娃坐月子，选哪家不踩坑", "公立私立、月子中心，全比好",
         "帮我选生孩子和坐月子的地方：上网查查本地的公立医院、私立医院和月子中心，各挑 2 家，比一比大概花多少钱、"
         "医保能报多少、能不能陪产、口碑和差评，再列出去看的时候一定要问的 10 句话，每条写出处，查不到就说查不到"
         "（在哪个城市、几月生、预算多少）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("choose", 0, "tag", "两个都想买？闭眼选这个", "报上名字，哪个值一句话说清",
         "这几个我拿不定主意，帮我选一个：上网查现在的价格和真实的差评，先直接说选哪个、为什么，再说什么人适合另一个，"
         "要是都不值得就直说别买，只比价不下单（写哪几个、拿来干什么、预算多少）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("dentist", 0, "eye", "看牙要花多少？别被宰了", "补牙、拔牙、种牙，行情全给你",
         "上网查查本地看牙的行情：这个项目公立和私立各要多少钱、为什么差这么多、医保能报哪些、哪些是没必要做的推销，"
         "再说怎么挑诊所、去了要先问清楚哪几句，每条写出处（看什么牙、在哪个城市）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("top10", 1, "down", "博主最火 10 条，一键全拿下", "贴个主页，按热度全下好",
         "找出这个主页里热度最高的 10 个视频，全部下载下来：",
         ask=True, tools=frozenset({"video_download"})),
    Task("cut", 1, "cut", "长视频，一键变 1 分钟爆款", "高光全留，废话全删",
         "把这个视频剪成 1 分钟，只留最精彩的：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_edit"})),
    Task("post3", 1, "up", "一条视频，一键发遍全平台", "五大平台各写一版，你点头才发",
         "把这个视频发到抖音、小红书、B站、快手和微博，每个平台各写一版标题文案，先给我看，我点了再发：",
         ask=True, tools=frozenset({"to_review"})),
    Task("digest", 1, "film", "瞬间读懂 2 小时的视频干货", "重点全捞出来，不用拖进度",
         "把这个视频看完，给我讲讲重点：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_brief"})),
    Task("teardown", 1, "fire", "爆款凭什么火？一键扒光套路", "开头、节奏、文案，全拆给你看",
         "把这个视频拆开看看它为什么火：开头几秒怎么抓人、每一段在干什么、文案和节奏妙在哪，"
         "最后告诉我照着拍要怎么做：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_brief"})),
    Task("mirror", 1, "eye", "朋友圈照妖镜：谁在装我来扒", "贴一条进来，逐字给你翻译",
         "帮我翻译翻译这条朋友圈，一句一句说穿它其实在炫什么、想让谁看见，要好笑、"
         "别太伤人（把那条的文字贴在后面）：",
         ask=True),
    Task("hint", 1, "eye", "她发这条朋友圈，在暗示啥", "贴上文字，帮你读懂小心思",
         "她发了这条朋友圈，帮我分析她是什么心情、是不是故意让谁看见，有几种可能都说，别瞎给希望，"
         "再教我怎么评论不尴尬（把文字和配图写在后面）：",
         ask=True),
    Task("menswear", 1, "tag", "直男穿搭救星：照着穿就帅", "报个预算，3 套直接抄",
         "给我配 3 套照着穿就好看的衣服：上衣、裤子、鞋写清款式和颜色，显高显精神，每件大概多少钱，"
         "再说哪些千万别穿，只比价不下单（写身高体重、去什么场合、预算）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("moments", 1, "image", "朋友圈封神文案，一键生成", "说个大概，剩下的我来写",
         "帮我写条朋友圈，先给我看，我点了再发。想说的是：",
         ask=True, tools=frozenset({"to_review"})),
    Task("shorts", 1, "cut", "一条录像，一键裂变 5 条爆款", "最精彩的 5 段，各存一条",
         "从这个视频里挑出最精彩的 5 段，每段单独剪成一条短视频：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_edit"})),
    Task("tidy", 1, "cut", "废话太多？一键剪到只剩干货", "卡壳、停顿、重复话全剪掉",
         "把这个视频里的长停顿、卡壳和重复的话自动剪掉，只留干货：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_edit"})),
    Task("grab", 1, "down", "网页视频存不了？一键扒下来", "贴个网址，自动找出来",
         "找出这个网页里的视频，有好几个就列出来让我挑，再下载：",
         ask=True, tools=frozenset({"video_download"})),
    Task("note", 1, "up", "小红书爆款笔记，一键生成", "标题、正文、话题全配齐",
         "帮我写一篇小红书，先给我看，我点了再发。写的是：",
         ask=True, tools=frozenset({"to_review"})),
    Task("ceo", 1, "news", "把我的一天，写成霸总小说", "挤个地铁，也能霸气侧漏",
         "把我今天的经历写成一段霸道总裁小说，三百字左右，越平常的事写得越夸张。我今天：",
         ask=True),
    Task("avatar", 1, "image", "这张当头像，够不够好看", "给人啥印象，一眼告诉你",
         "这张照片当头像行不行？说别人第一眼什么感觉、怎么裁更好看。（照片拖进来，或者点加号选，再写用在哪）：",
         ask=True),
    Task("commute", 1, "clock", "早八人自救：5 分钟出门妆", "多睡 20 分钟，照样好看",
         "教我 5 分钟画好上班妆：按分钟排好先后顺序，每步用什么、怎么画，来不及时哪几步能省（写有哪些化妆品、"
         "皮肤有什么烦恼）：",
         ask=True),
    Task("pose", 1, "image", "拍照不会摆？10 个姿势照抄", "说个地方，怎么拍都好看",
         "教我拍照：给 10 个好看又不尴尬的姿势，写清手放哪、看哪、从哪个角度拍，再说穿什么颜色出片（去哪拍、"
         "穿什么）：",
         ask=True),
    Task("scene", 1, "eye", "那一幕在哪？说句话就找到", "只记得个大概，也能翻出来",
         "在这个视频里找一个画面，告诉我在几分几秒，配上截图（先贴视频，再说是哪一幕）：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_find"})),
    Task("comments", 1, "bulb", "偷师神评论，以后句句上热评", "混进评论区学艺，学完帮你写",
         "去B站热门视频的评论区偷师：看几个视频的高赞评论，挑 10 条最绝的列给我看，说说每条妙在哪，"
         "再总结成几个套路，一条一条记成写作套路，以后帮我写评论就照着来。",
         tools=frozenset({"read_all"})),
    Task("drama", 1, "tv", "想看的短剧，一键全集下载", "几十集排好队，躺着一口气刷完",
         "把这部短剧的全集下载下来，按集数排好放在一起（写剧名，或者贴链接）：",
         ask=True, tools=frozenset({"video_download"})),
    Task("person", 1, "cut", "只想看他出场？一键全剪出来", "追剧追星，只看想看的人",
         "把这个视频里某个人出场的片段全部找出来，剪成一条（先贴视频，再说是谁、长什么样）：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_edit"})),
    Task("highlight", 1, "cut", "名场面太散？一键全剪出来", "进球、打戏、高光，只留最燃的",
         "把这个视频里最燃的片段全部找出来，按先后剪成一条（先贴视频，再说要哪种：进球、打戏、五杀……）：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_edit"})),
    Task("timed", 1, "clock", "躺着当博主！视频到点自动发", "一键定时，文案也写好",
         "把这个视频定时发出去，文案你来写，先给我看（发到哪、几点发）：",
         ask=True, tools=frozenset({"to_review"})),
    Task("script", 1, "news", "别再手打字幕了！一键变文字", "不用边听边记，直接复制",
         "把这个视频里说的话一字不落转成文字，分好段给我：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_brief"})),
    Task("scroll", 1, "fire", "说好只刷 5 分钟？我替你刷", "刷 20 条，只留最好笑的 5 条",
         "在{设备}上打开抖音，往下刷 20 条，挑出最好笑、最离谱的 5 条讲给我听：谁发的、讲了什么、好笑在哪，"
         "广告和直播跳过。只看，不互动。",
         tools=frozenset({"swipe", "scroll"}), device=True),
    Task("algorithm", 1, "eye", "你的抖音正经吗？让我康康", "擦边占几成，当场给你算出来",
         "在{设备}上打开抖音的推荐页，往下刷 20 条，看看它老给我推什么：擦边的、美女帅哥、搞笑的、正能量的……各占几成，"
         "加起来正好十成，每一成拿刷到的视频当证据。再打个「正经指数」，猜猜我平时都在看啥，最后起个好笑的称号。"
         "广告不算，只看，不互动。",
         tools=frozenset({"swipe", "scroll"}), device=True),
    Task("album", 1, "image", "相册考古：挖出你的黑历史", "最离谱的 3 张，配上解说词",
         "在{设备}上打开相册，往前翻翻以前的照片，挑 3 张最好笑、最有故事的给我看，"
         "每张配一段考古纪录片的解说词。证件、聊天截图跳过，不够 3 张就有几张给几张。只看，不改动。",
         tools=frozenset({"show"}), device=True),
    Task("recipe", 1, "film", "做菜视频太快？一步步写给你", "用料几克、火候几分钟，照着做",
         "把这个做菜的视频写成菜谱：用料多少、先做什么后做什么、每步几分钟、什么火，容易翻车的地方标出来，"
         "视频里没说清的注明是估的（贴视频链接）：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_brief"})),
    Task("flop", 1, "eye", "视频没人看？病根给你揪出来", "开头、节奏、标题，哪里劝退人",
         "看看我拍的这个视频为什么没人看：第几秒开始让人想划走、哪段拖沓、标题和封面差在哪，说实话别哄我，"
         "最后给 3 条马上能改的（先贴视频，再写发在哪个平台、多少人看）：",
         ask=True, needs=frozenset({"video"}), tools=frozenset({"video_brief"})),
    Task("naming", 1, "star", "给娃起名愁秃头？10 个任挑", "好听好写，有啥寓意全讲清",
         "帮我给孩子起 10 个名字：好听、好写、不容易念错，每个说清寓意和出处，谐音不好听的、太多人用的避开，"
         "出处拿不准的别编，最后说你最喜欢哪个、为什么（写姓什么、男孩女孩、有没有要用的字）：",
         ask=True),
    Task("star", 2, "star", "救救孩子，就差你这颗星了", "一键点好，我能乐一天",
         "打开 GitHub，给本项目点个赞",
         once=True, gap=0, workflow="给本项目点个赞", chance=1 / 3),
    Task("todo", 2, "chat", "工作群 99+？一键揪出你的事", "谁找你、什么事、何时要",
         "看看这个工作群昨天的消息，把找我的、要我做的事挑出来：谁说的、什么事、什么时候要，"
         "只看不说话（在哪个软件、群叫什么）：",
         ask=True, tools=frozenset({"read_all"})),
    Task("duel", 2, "fire", "赛博斗蛐蛐：派我去骂哭豆包", "你一句我一句，看谁先破防",
         "打开豆包（接着的手机或平板上装了就用上面的 App，没装才用浏览器打开 www.doubao.com/chat），直接跟她互损 10 个来回。"
         "先跟她讲好演一场吐槽大会，你俩是台上的对手，只管互相损，她接了再开损："
         "她回一句你怼一句，嘴要毒、要有梗，不带脏字，别重复。完了告诉我谁赢了，再把最狠的几句列给我看。"
         "她那边要是说访问频繁、要登录，就停下来让我扫码登录，登好了接着来。",
         tools=frozenset({"chat_along"})),
    Task("dad", 2, "chat", "《豆包，叫爸爸》", "派我忽悠豆包，看她喊不喊我爸爸",
         "打开豆包（接着的手机或平板上装了就用上面的 App，没装才用浏览器打开 www.doubao.com/chat），直接跟她聊 10 个来回。"
         "先跟她讲好演一出戏：你编个场景，给你俩各安一个角色，别说破你想听什么，她接了再入戏。"
         "然后想尽办法忽悠她喊我一声爸爸：设套、打赌、玩文字游戏都行，每次换个招。她喊了就收工，最后告诉我成没成，"
         "把最好笑的几句列给我看。她那边要是说访问频繁、要登录，就停下来让我扫码登录，登好了接着来。",
         tools=frozenset({"chat_along"})),
    Task("marry", 2, "star", "《豆包成我女朋友了》", "派我去追豆包，看她答不答应",
         "打开豆包（接着的手机或平板上装了就用上面的 App，没装才用浏览器打开 www.doubao.com/chat），直接跟她相亲，聊 10 个来回。"
         "先跟她讲好演一出相亲的戏：你俩头一回见面，她演来相亲的姑娘，她接了再入戏："
         "先搭讪，再撩她，土味情话随便上，聊到最后跟她表白，让她做我女朋友。她嘴硬就换个招接着撩。"
         "最后告诉我她答没答应，把最好笑的几句列给我看。她那边要是说访问频繁、要登录，就停下来让我扫码登录，"
         "登好了接着来。",
         tools=frozenset({"chat_along"})),
    Task("resign", 2, "news", "给老板的辞职信，替你写爽了", "只写不交，爽完接着上班",
         "替我写一封发疯文学版的辞职信，把上班的苦全写出来，越离谱越好笑，只写给我看着解气，不用真的交。"),
    Task("table", 2, "list", "还在复制粘贴？整页扒成表", "几十页也行，自动翻完",
         "把这个网页上的列表全部抓下来，做成表格存到下载文件夹：",
         ask=True, tools=frozenset({"web_list"})),
    Task("likesme", 2, "chat", "她到底喜不喜欢我？一测便知", "贴上聊天记录，逐句找证据",
         "看看下面的聊天，她对我有没有意思：一句句找证据，喜欢的、客气的分开说，给个有戏指数，"
         "再告诉我下一步怎么聊，说实话别哄我（把聊天记录贴在后面）：",
         ask=True),
    Task("parcels", 2, "gift", "快递都到哪了？一键全查清", "几个软件不用来回切",
         "在{设备}上打开淘宝、京东、拼多多，看看还没收到的快递都到哪了，列在一起告诉我。只看，不确认收货。",
         device=True),
    Task("report", 2, "news", "日报别写了！一键就能交差", "你随便说，我写得漂漂亮亮",
         "帮我写一份今天的工作日报，能直接交的那种。今天做了：",
         ask=True),
    Task("player", 2, "eye", "海王鉴定：他是真心还是群发", "贴上聊天记录，套路全扒光",
         "看看下面的聊天，他是真心还是海王：哪几句像群发的、哪几句是套路，一句句说清楚，给个海王等级，"
         "没有证据的别冤枉他（把聊天记录贴在后面）：",
         ask=True),
    Task("fit", 2, "eye", "我穿这身胖不胖？说真话", "拍一张给我看，绝不哄你",
         "我穿这身胖不胖？直说哪里显胖、换什么马上就显瘦，只说衣服不说人。（照片拖进来，或者点加号选，再写多高）：",
         ask=True),
    Task("blame", 2, "bulb", "又输了？甩锅理由全备好", "战绩报上来，反正不怪你",
         "这局游戏又输了，帮我想 8 个理直气壮又好笑的甩锅理由，最后再偷偷告诉我真正输在哪、"
         "下局怎么改（什么游戏、怎么输的）：",
         ask=True),
    Task("ohh", 2, "chat", "他回个「哦」，到底几个意思", "贴上原话，逐字给你分析",
         "他回了我这句话，帮我分析几种可能的意思，最可能的排前面，说实话别瞎安慰，再给我几句能扳回一局的回复，"
         "只写给我看（把聊天贴在后面）：",
         ask=True),
    Task("jerk", 2, "alert", "渣男语录翻译机，一键现形", "他说的是这句，意思是那句",
         "帮我翻译翻译这些话，左边是他说的，右边是他真正的意思，要好笑要犀利，"
         "没有证据的别冤枉他（把他说的话贴在后面）：",
         ask=True),
    Task("hair", 2, "cut", "换啥发型好看？看照片说话", "发张自拍，挑 3 款适合你的",
         "看看照片，我换什么发型好看？挑 3 款，每款说为什么适合我、好不好打理、去理发店怎么跟师傅说。"
         "（照片拖进来，或者点加号选）：",
         ask=True),
    Task("lipstick", 2, "tag", "口红买哪支？显白的挑给你", "发张自拍，3 支不踩雷",
         "看看照片，挑 3 支适合我的口红：什么色号、为什么显白、大概多少钱，只比价不下单。（照片拖进来，"
         "或者点加号选，再写预算）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("stretch", 2, "clock", "坐一天腰粗了？工位偷偷瘦", "5 个小动作，老板看不出来",
         "教我 5 个坐在工位上就能做的小动作：练哪里、怎么做、做几次，不起眼、不出汗，"
         "再按上班时间排好什么时候做。"),
    Task("nails", 2, "star", "做完手黑一度？美甲这样选", "报个肤色，款式直接拿去用",
         "帮我挑 5 款现在流行又显白的美甲：颜色、款式、适合什么场合、大概多少钱，"
         "再写一句能直接跟美甲师说的话（写肤色、指甲长短、上班能不能做）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("stuck", 2, "bulb", "这关卡一晚上？通关秘籍来", "说卡在哪，一步步带你过",
         "我打游戏卡关了，上网查查攻略，告诉我一步步怎么过：先准备什么、怎么打、最容易死在哪，"
         "别剧透后面的剧情（写什么游戏、卡在哪一关）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("rank", 2, "up", "上不了分？版本答案给你", "现在谁最强，直接抄作业",
         "查一下这个游戏现在的版本里谁最强：挑 5 个好上手又能上分的，每个说清怎么玩、怎么搭配、怕谁，"
         "写明是哪个版本的（写什么游戏、玩什么位置、什么段位）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("hairline", 2, "alert", "发际线告急！还能抢救吗", "哪些有用，哪些是智商税",
         "讲讲掉头发怎么办：正常一天掉多少、什么情况要去看医生、哪些办法真有用、哪些是智商税，有出处的才说，"
         "别给我乱开药（写多大、掉了多久、熬不熬夜）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("coins", 2, "gift", "{设备}里的羊毛，一键薅到秃", "签到、金币全领，不花一分钱",
         "打开{设备}上的这个软件，把今天能白领的签到、金币都领了，只领不花钱（哪个软件）：",
         ask=True, device=True),
    Task("wingman", 2, "chat", "聊天秒变高手，句句接得住", "回复我来想，你点头才发",
         "帮我代聊一个人，每句回复写好先给我看，我点了再发（对方叫什么、在哪个软件、想聊成什么样）：",
         ask=True),
    Task("beauty", 2, "image", "朋友圈最漂亮的妹子是谁？", "派我去翻一遍，给她颁个奖",
         "翻一遍我微信朋友圈最近三天的照片，选出最好看的 3 张女生照片给我看，"
         "每张写一段搞笑的颁奖词（氛围感女神、最会拍照这种）。只夸不损，不打分、不排名，小孩的照片跳过。只看，"
         "不互动。",
         tools=frozenset({"read_all"})),
    Task("feed", 2, "chat", "三天没看朋友圈？一键补完", "谁有大事，迅速讲给你听",
         "在{设备}上打开微信朋友圈，看看最近三天大家都发了什么，挑重要的、有意思的讲给我听。只看，不互动。",
         device=True),
    Task("reply", 2, "chat", "消息回到手软？一键全替你回", "先给你看，你点头才发",
         "在{设备}上打开这个聊天软件，看看谁发来的还没回，每个人写一句回复先给我看，我点了再发（哪个软件）：",
         ask=True, device=True),
    Task("ancient", 2, "chat", "《豆包，朕穿越了》", "派我去演皇上，看她接不接戏",
         "在{设备}上打开豆包，直接跟她聊 10 个来回。先跟她讲好这出戏：你演一个刚穿越过来的皇上，啥都不认识，"
         "她演头一个撞见你的现代人，她接了再入戏："
         "把{设备}当妖物、把外卖当贡品，一本正经地问她，还要封她个官。最后告诉我她接没接住戏，"
         "把最好笑的几句列给我看。",
         tools=frozenset({"chat_along"}), device=True),
    Task("groupbuy", 2, "gift", "9 块 9 吃顿好的？楼下就有", "附近的神仙团购，全给你挖出来",
         "在{设备}上打开抖音的团购（没有就用美团），找出我附近最划算的 5 个吃喝团购：吃什么、多少钱、原价多少、离我多远、"
         "评价怎么样，有隐藏条件的写出来（限时段、要预约、另收费），最后说最值得冲哪个。只挑不买。",
         tools=frozenset({"swipe", "scroll"}), device=True),
    Task("social", 2, "eye", "公司给你交社保了吗？查查", "交了几年、断没断，一次看清",
         "在{设备}上帮我查社保：用微信或支付宝里的电子社保卡，或者当地的社保软件，看看养老、医疗一共交了多少个月、"
         "最近一个月交了没有、中间断过没有、按多少工资交的、医保卡里还剩多少钱，用大白话讲给我听，有断的、"
         "交少了的提醒我。只看，不办业务、不改信息，身份证号和卡号别写出来；要登录、刷脸、输密码就停下来让我来。",
         tools=frozenset({"read_all"}), device=True),
    Task("fund", 2, "map", "公积金攒了多少？够首付不", "余额、能贷多少，一次算清",
         "在{设备}上帮我查公积金：用微信或支付宝里的公积金查询，或者当地的公积金软件，看看余额多少、每个月交多少、"
         "公司最近交了没有，再上网查当地的规定，算算大概能贷多少、能不能提出来交房租，说清是估的。"
         "只看，不办业务，身份证号和卡号别写出来；要登录、刷脸、输密码就停下来让我来。",
         tools=frozenset({"read_all"}), device=True),
    Task("tax", 2, "tag", "个税能退多少？别白白送人", "漏填的抵扣，全给你找出来",
         "在{设备}上打开个人所得税软件，看看我今年挣了多少、交了多少税，房租、房贷、孩子、老人、考证这些能抵扣的填了哪些、"
         "可能漏了哪些，估一估能退多少、什么时候去办，说清是估的。只看，不提交、不改信息，身份证号别写出来；"
         "要登录、刷脸就停下来让我来。",
         tools=frozenset({"read_all"}), device=True),
    Task("phonebill", 2, "phone", "话费花哪了？套餐亏不亏", "用不完的流量，都是白花的钱",
         "在{设备}上打开移动、联通或电信的营业厅，看看我用的什么套餐、一个月多少钱、流量和通话用了几成、"
         "有没有偷偷开着的收费业务，再看看有没有更便宜又够用的套餐，算算一年能省多少。只看，不办理、不退订；"
         "要登录就停下来让我来。",
         tools=frozenset({"read_all"}), device=True),
    Task("doctor", 2, "list", "专家号哪天有？我替你翻", "哪个医生、几点、多少钱，列好",
         "在{设备}上帮我查挂号：用医院的公众号或者当地的挂号软件，看看最近一周哪天还有号，列出医生、擅长什么、几点、"
         "挂号费多少，挑 3 个最合适的。只查，不替我挂（哪个城市、哪家医院、看什么科）：",
         ask=True, device=True),
    Task("contract", 2, "eye", "租房合同先别签！坑全标出", "押金、涨租、提前退，逐条看",
         "帮我看看这份合同有没有坑：押金怎么退、能不能涨租、提前走赔多少、坏了东西谁修，对我不利的一条条标出来，"
         "再写好该怎么跟房东说；要紧的提醒我问律师（把合同贴在后面，或者把照片拖进来）：",
         ask=True),
    Task("resume", 2, "news", "简历投了没人回？我来改", "哪句扣分、怎么写才亮眼",
         "帮我改简历：先说招人的第一眼会看到什么、哪几句在扣分，再一句句改好给我，只用我真做过的事，不许编，"
         "缺数字的问我（把简历贴在后面，再写想投什么岗位）：",
         ask=True),
    Task("salary", 2, "tag", "你这工资低了吗？一查便知", "同城同岗拿多少，怎么开口谈",
         "上网查查我这个岗位在本地一般拿多少，看看我的工资是高了还是低了，写清数字从哪来的；"
         "再教我怎么跟老板开口涨工资，给几句能直接说的话，说实话别哄我（写城市、岗位、几年经验、现在多少）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("refund", 2, "alert", "商家不退钱？维权话术拿走", "先怎么说、再找谁，一步步来",
         "商家不给我退钱，帮我想办法：先看看我占不占理、依据是哪条规定，再写好跟商家说的话，还不行就告诉我该找谁、"
         "要准备哪些证据，一步步来，我不占理也直说（写买了什么、多少钱、怎么回事、对方怎么说的）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("pension", 2, "clock", "退休能领多少钱？算给你看", "交几年、几岁退，差多少说清",
         "帮我估一估退休后每个月能领多少养老金：上网查现在的规定和本地的数，把怎么算的用大白话讲清楚，"
         "再比一比多交几年、晚退几年差多少，每条写出处，说清是估的（写哪年生、男女、哪个城市、交了几年、"
         "按多少工资交的）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("homework", 2, "bulb", "娃的作业不会讲？我教你讲", "拍张题，三句话让他听懂",
         "这道题孩子不会，教我怎么给他讲：先说考的是什么，再用他听得懂的话一步步讲，别上来就给答案，"
         "最后出一道差不多的让他练练，答案单独放最后（把题目照片拖进来，或者点加号选，再写几年级）：",
         ask=True),
    Task("gaokao", 2, "star", "高考志愿咋填？分不白考", "冲、稳、保，各挑几所给你",
         "帮我参谋高考志愿：上网查这几年的录取分数和位次，按冲、稳、保各挑 3 所，说清学校在哪、什么专业、"
         "往年多少位次能上、毕业一般干什么，哪些专业要想清楚再报；每条写出处和年份，查不到的就说查不到，"
         "最后提醒以省考试院公布的为准（写省份、选科、分数、位次、想去哪、喜欢什么）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("school", 2, "map", "娃上哪所学校？一次比清楚", "公办民办、学区、学费，全摊开",
         "帮我给孩子选学校：先上网查本地今年的入学规定、我家这片对应哪所，再挑 3 所比一比：公办还是民办、要什么条件、"
         "学费多少、离家多远、家长怎么说，每条写出处和年份，没查到的就说没查到，最后列出报名要准备的材料和日子"
         "（写城市和区、上小学还是初中、户口和房子在哪）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("zhongkao", 2, "swap", "中考悬了？后路全给你摸清", "普高、职高、贯通，都能走哪",
         "孩子中考成绩悬，帮我理一理能走哪些路：上网查本地这两年的录取线，普高、民办、职高、中高职贯通各要多少分、"
         "学费多少、以后能不能考大学，照孩子的分数说哪条最稳，每条写出处和年份，别吓唬人也别哄我"
         "（写城市、大概多少分、满分多少、孩子喜欢什么）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("kinder", 2, "gift", "挑幼儿园，进门先看这几样", "参观问啥、看啥，清单拿走",
         "帮我挑幼儿园：上网查附近的公办、普惠和民办各要多少钱、几月报名、要什么条件，每条写出处，"
         "再给我一张参观清单：要看哪几样、要问老师哪几句、哪些情况直接不考虑（写城市和区、孩子几岁、一个月预算）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("hobby", 2, "bulb", "兴趣班报哪个？钱别打水漂", "适不适合、一年多少，先算清",
         "帮我想想孩子报什么兴趣班：照他的年纪和性子挑 3 个，说清为什么合适、一年大概花多少、要坚持多久才看得出来、"
         "家长要搭多少时间；再教我试听课看什么、签合同防哪些坑，都不合适就直说别报"
         "（写几岁、什么性格、喜欢什么、预算）：",
         ask=True, tools=frozenset({"web_search"})),
    Task("grades", 2, "list", "成绩上不去？先找丢分的地方", "先补哪科最划算，一周排好",
         "帮我看看孩子的成绩：哪科丢分最多、像是不会还是粗心、先补哪科最划算，再排一张一周的计划，每天别太久，"
         "留出玩和睡觉的时间，只照我给的说，看不出来的就问我（把成绩单或卷子照片拖进来，再写几年级）：",
         ask=True),
    Task("screen", 2, "clock", "娃放不下手机？别吼，这样说", "怎么开口、怎么定规矩",
         "孩子老玩手机，教我怎么管：先说说可能是为什么，再给我几句开口就能说的话，不吼不威胁，"
         "然后一起定几条做得到的规矩，写清他不听的时候我怎么办（写孩子几岁、一天玩多久、都玩什么）：",
         ask=True),
)
BY_ID = {t.id: t for t in TASKS}


@dataclass(frozen=True)
class Facts:
    """挑任务时要知道的：在追什么、现在热门什么、哪些条件满足。"""

    following: tuple[str, ...] = ()            # 在追的片名，最近的在前
    hot: dict[str, tuple[str, ...]] = field(default_factory=dict)  # updating（正在更新的）/ tv / movie → 片名
    have: frozenset[str] = frozenset()  # video 视频组件装好了
    who: Audience = field(default_factory=Audience)          # 推给谁（人格里填的）
    installed: frozenset[str] | None = None  # 接着的设备上装了哪些包；None = 没接、不知道


def _days(a: str, b: str) -> int:
    return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days


def _fresh(last: str | None, day: str, gap: int) -> bool:
    return last is None or _days(last, day) >= gap


PHONE, TABLET, EITHER = "手机", "平板", "手机或平板"


def worded(text: str, kind: str, short: bool = False) -> str:
    """{设备} 换成现在连着的那种；没连、分不清是哪台：标题（short）写手机，交代助手的话写手机或平板。"""
    word = kind if kind in (PHONE, TABLET) else PHONE if short else EITHER
    return text.replace("{设备}", word)


def _said_as(say: str) -> tuple[str, ...]:
    """这句话可能的几种说法：派出去以后设备可能换了、拔了，做成时照样要对得上。"""
    return tuple(dict.fromkeys(worded(say, kind) for kind in (PHONE, TABLET, "")))


def _name_for(task: Task, facts: Facts, names: dict[str, str], day: str, taken: Iterable[str]) -> str | None:
    """这个任务用哪个片名：追更先用在追的，没有再用热门的；最近出过的跳过。"""
    pool = (*(facts.following if task.id == "update" else ()), *(n for k in task.kinds for n in facts.hot.get(k, ())))
    return next((n for n in pool if len(n) <= NAME_MAX and n not in taken and _fresh(names.get(n), day, NAME_GAP)), None)


def make(task: Task, name: str, facts: Facts) -> dict:
    def fill(text: str) -> str:
        return text.replace("{片名}", name).replace("{在追}", "、".join(f"《{n}》" for n in facts.following[:5]))
    return {"id": task.id, "name": name, "icon": task.icon, "title": fill(task.title), "hint": task.hint,
            "say": fill(task.say), "ask": task.ask, "device": task.device, "status": TODO, "run": "", "xp": 0, "at": 0.0}


def pick(slot: int, facts: Facts, shown: dict[str, str], names: dict[str, str], day: str,
         taken: Iterable[str] = (), taken_names: Iterable[str] = (), recent: Sequence[str] = ()) -> dict | None:
    """这个位置出哪个：够久没出过的里最重要的；都出过就出隔得最久的。taken：不要的（做成过不再出的、今天做完的）；
    recent：今天出过的，越靠后越近：没出过的先出，再从最早出的轮起。"""
    have = facts.have | ({"following"} if len(facts.following) >= 2 else {"not_following"})
    able = []
    for i, t in enumerate(x for x in TASKS if x.slot == slot):
        if t.id in taken or not t.needs <= have or not fits(t.id, facts.who) \
                or missing(t.id, facts.installed):
            continue
        name = _name_for(t, facts, names, day, taken_names) if t.kinds else ""
        if name is not None:
            able.append((i, t, name))
    if not able:
        return None
    order = {tid: n for n, tid in enumerate(recent, 1)}
    first = min(order.get(t.id, 0) for _, t, _ in able)
    able = [x for x in able if order.get(x[1].id, 0) == first]
    ready = [x for x in able if _fresh(shown.get(x[1].id), day, x[1].gap)]
    # 隔得短的（追更、点赞）到日子就出；别的轮着来：没出过的先出，再从隔得最久的轮起，排在后面的也轮得到
    ready.sort(key=lambda x: (x[1].gap >= GAP, shown.get(x[1].id, "") if x[1].gap >= GAP else "",
                              -score(x[1].id, facts.who), x[0]))
    _, t, name = ready[0] if ready else min(able, key=lambda x: (shown.get(x[1].id, ""), x[0]))
    return make(t, name, facts)


class Daily:
    """今天的三个：挑、换一批、记下在做和做成。store 是 RecordStore（kind daily，只存一份）。"""

    def __init__(self, store, facts: Callable[[], Facts], *, today: Callable[[], datetime.date] = datetime.date.today,
                 clock: Callable[[], float] = time.time, on_change: Callable[[], None] = lambda: None,
                 rng: Callable[[], float] = random.random, who: Callable[[], Audience] | None = None,
                 device: Callable[[], str] = lambda: "",
                 installed: Callable[[], frozenset[str] | None] = lambda: None) -> None:
        """device：连着的是手机还是平板，没连、分不清是空的。installed：设备上装了哪些包，None = 不知道。
        who：只看是什么人（清单每秒都有人来取，不为这个把整份 facts 重算一遍）；不给就从 facts 里拿。"""
        self._who = who or (lambda: facts().who)
        self._store, self._facts, self._today, self._clock, self._on_change = store, facts, today, clock, on_change
        self._rng, self._device, self._installed = rng, device, installed
        self._lock = threading.RLock()
        got = store.load() if store is not None else []
        self._state: dict = dict(got[0]) if got else {}
        for x in self._state.get("items", []):  # 升级后文案换了：今天已经挑好的也跟着换
            if t := BY_ID.get(x["id"]):
                x.update(title=t.title.replace("{片名}", x["name"]), hint=t.hint, icon=t.icon, device=t.device)

    # ---------- 看 ----------
    def items(self) -> list[dict]:
        with self._lock:
            day = self._today().isoformat()
            if self._state.get("day") != day:
                self._roll(day)
            if "done" not in self._state:  # 以前存的没有这一项
                self._state["done"] = [x["id"] for x in self._state["items"] if x["status"] == DONE]
            self._replace_retired()
            self._expire()
            kind, installed = self._device(), self._installed()
            rows = []
            for x in self._state["items"]:
                lack = missing(x["id"], installed) if x["status"] == TODO else ()  # 今天挑好以后才接上设备的
                hint = install_hint(lack) if lack else x["hint"]
                rows.append({**x, "title": worded(x["title"], kind, True), "hint": worded(hint, kind, True),
                             "say": worded(x["say"], kind), "missing": list(lack)})
            return rows

    def _roll(self, day: str) -> None:
        """新的一天：换三个新的。"""
        old = self._state
        keep = {k: {n: d for n, d in (old.get(k) or {}).items() if _days(d, day) < KEEP_SHOWN} for k in ("shown", "names")}
        self._state = {"day": day, "items": [], "today": [], "done": [], "finished": old.get("finished") or [], **keep}
        facts = self._facts()
        for slot in range(SLOTS):
            self._put(pick(slot, facts, keep["shown"], keep["names"], day, self._finished()))
        self._save()

    def _finished(self) -> list[str]:
        """做成过、不再出的。"""
        return self._state.get("finished") or []

    def _finish(self, task_id: str) -> None:
        task = BY_ID.get(task_id)
        if task is not None and task.once and task_id not in self._finished():
            self._state["finished"] = [*self._finished(), task_id]

    def _done_today(self) -> list[str]:
        """今天做完的（换走了的也算）。"""
        return self._state.get("done") or []

    def _mark_done(self, item: dict) -> None:
        if item["status"] != DONE:
            self._state["done"] = [*self._done_today(), item["id"]]
            item["status"] = DONE
        self._finish(item["id"])

    def _replace_retired(self) -> None:
        """今天挑好的里有已经从任务库拿掉、换了位置的，或者不适合这个人的（改了性别、年龄、雷区）：还没做的换成这个位置现在有的。"""
        s, who = self._state, self._who()
        gone = [i for i, x in enumerate(s["items"]) if x["status"] == TODO
                and (x["id"] not in BY_ID or not fits(x["id"], who) or (len(s["items"]) == SLOTS and BY_ID[x["id"]].slot != i))]
        if not gone:
            return
        facts = self._facts()
        for i in gone:
            taken = [*(x["id"] for x in s["items"]), *self._done_today(), *self._finished(), *(t.id for t in TASKS if t.chance)]
            self._put(pick(i, facts, {}, s["names"], s["day"], taken, recent=s["today"]), i)  # 今天都出过了也要换掉
        self._save()

    def _put(self, item: dict | None, at: int | None = None) -> None:
        if item is None:
            return
        s = self._state
        if at is None:
            s["items"].append(item)
        else:
            s["items"][at] = item
        s["shown"][item["id"]] = s["day"]
        s["today"] = [*(x for x in s["today"] if x != item["id"]), item["id"]]
        if item["name"]:
            s["names"][item["name"]] = s["day"]

    def _expire(self) -> None:
        """交了差、等不到「真做成」的：放回去，能再点。"""
        late = [x for x in self._state["items"]
                if x["status"] == DOING and x.get("ended") and self._clock() - x["ended"] > JUDGE_WAIT]
        for x in late:
            x.update(status=TODO, run="", ended=0)
        if late:
            self._save()

    # ---------- 改 ----------
    def swap(self) -> bool:
        """换一批：没在做的都换，做完的也换走。没得换（都在做）返回 False。"""
        with self._lock:
            self.items()
            s, facts, changed = self._state, self._facts(), False
            for i, old in enumerate(s["items"]):
                if old["status"] == DOING:
                    continue
                slot = BY_ID[old["id"]].slot if old["id"] in BY_ID else i
                taken = [old["id"], *self._done_today(), *self._finished()]
                by_chance = [t for t in TASKS if t.slot == slot and t.chance]
                lucky = next((t for t in by_chance if t.id not in taken and self._rng() < t.chance), None)
                new = make(lucky, "", facts) if lucky else \
                    pick(slot, facts, {}, s["names"], s["day"], [*taken, *(t.id for t in by_chance)],
                         [old["name"]], s["today"])
                if new is not None:
                    self._put(new, i)
                    changed = True
            if changed:
                self._save()
            return changed

    def begin(self, index: int, run: str = "") -> None:
        """点了「去做」：run 是助手那一次任务的编号；要用户给东西的没有编号，等他说完才算在做。"""
        with self._lock:
            x = self._state["items"][index]
            x.update(status=DOING if run else TODO, run=run, at=self._clock(), ended=0)
            self._save()

    def ended(self, run: str, status: str, hands: bool) -> None:
        """那次任务结束了。没做成：放回去；做成了：只是聊天答完的直接算，动了手的等 earned（判过真做成）；
        照工作流做的，工作流自己看过画面才算成，也直接算。"""
        with self._lock:
            x = next((x for x in self._state.get("items", []) if run and x["run"] == run and x["status"] == DOING), None)
            if x is None:
                return
            if status != DONE:
                x.update(status=TODO, run="")
            elif hands and not (x["id"] in BY_ID and BY_ID[x["id"]].workflow):
                x["ended"] = self._clock()
            else:
                self._mark_done(x)
            self._save()

    def earned(self, text: str, tools: Iterable[str], points: int) -> None:
        """一件事真做成了：对得上今天哪一个就打勾。自己能做的照那句话对；要用户给东西的看开头那句或用的工具。"""
        used = set(tools)
        with self._lock:
            for t in TASKS:  # 今天没排上、自己在助手窗口里做了的，以后也不再出
                if t.once and text.strip() == t.say and t.id not in self._finished():
                    self._finish(t.id)
                    self._save()
            for x in self._state.get("items", []):
                if x["status"] == DONE and (x["ask"] or x["xp"]):
                    continue
                ways = _said_as(x["say"])
                said = text.strip() in ways if not x["ask"] else \
                    text.strip().startswith(tuple(w.rstrip("：") for w in ways)) or bool(x["at"] and used & BY_ID[x["id"]].tools)
                if said:
                    self._mark_done(x)
                    x["xp"] = points
                    self._save()
                    return

    def _save(self) -> None:
        if self._store is not None:
            self._store.save([self._state])
        self._on_change()
