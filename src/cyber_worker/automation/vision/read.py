"""「读取」步骤：把窗口里框出的一块读成一段一段：一条消息（人名 + 说的话、折成几行的一段话）一段，
一张图片一段（记成「[图片]」占位）。

先分栏：框里常常连着几块面板（左边会话列表、中间聊天、右边群公告），按同一高度从左到右读会把几栏的字交错在一起，
所以先找出上下贯通的分界线（面板边框、底色交界），每一栏各自从上往下读。不按空白竖条分：聊天里左右两边的气泡中间常常是空的，
那样会把「别人说的」和「我说的」拆成两栏。
再合块：同一栏里上下挨得近（间距不到 MERGE_GAP 个字高）、左边对齐的几行合成一段，用换行连起来；还要底色一样
（同一个气泡里），或者上面那行在底板上、下面那行在气泡里（人名在他的消息正上方）：聊天排得紧的时候，消息和下一个人的
名字也挨得很近，光看间距会把一屏消息合成一段，底色（气泡和底板）分得开。
监控拿这些段和上次读到的对齐，找出新的；一条消息被拆成几行的话，旧消息换一下行就会被当成新的。
图片只记位置不看内容：头像比图片小（MIN_IMAGE 以下），不算；带字的方块（聊天气泡）也不算。
"""

from __future__ import annotations

import functools
import itertools
import re
from collections.abc import Callable
from dataclasses import replace

import cv2
import numpy as np

from cyber_worker.automation.vision import text_lines, voice_notes
from cyber_worker.automation.vision.avatars import AVATAR_REACH, FACE_LINE, PART_NEAR, Block, avatar_column, find_avatars
from cyber_worker.automation.vision.beside import IMAGE, SMALL_TEXT, caption, legible, outermost, picture_beside
from cyber_worker.automation.vision.beside import inside as in_box
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.automation.vision.panes import separators

MIN_IMAGE = 60  # 图片至少这么宽、这么高（点）：头像、表情小图标不算
MERGE_GAP = 0.8  # 上下两行间距不到这么多个字高，又左边对齐：同一段（人名和他的话、折行）
NAME_GAP = 1.6  # 底板上的人名到他的气泡里的第一行：深色主题下隔得远一点（QQ 隔了 0.9 个字高）
BUBBLE_GAP = 2.5  # 同一个气泡里（中间一直是气泡色）：引用框和正文之间隔得再远也是一条消息
ALIGN = 1.5  # 左边差不到这么多个字高算对齐
PRINT_SURE = 0.8  # 图里印的字认得没这么准的不写：截图缩小后的字、花纹会认成一串碎字（实测准的都在 0.95 以上，碎字 0.7 以下）
COLON_SAID = re.compile(r"^([^\s:：]{1,16})\s*[:：]\s*(\S.*)$")  # 一行「名字：内容」：朋友圈评论、楼中楼回复
CHROME = re.compile(r"^[\d,]+\+?\s*条新消息$|^有新消息$|^回到底部$"
                    r"|^(共|查看)\s*\d+\s*条回复")  # 浮着的按钮、评论区「共 8 条回复，点击查看」：不是谁说的话。
# 「展开 2 条回复」留着：跟在那条评论后面，看得出下面还有没展开的回复
# 内容下面的发布时间那一行（「2026-10-11 20:51」「6天前」「昨天 15:13 重庆 回复」「4月5日」）
META = re.compile(r"^\d{4}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}|^\d+\s*(秒|分钟|小时|天|周)前"
                  r"|^(昨天|前天|今天|刚刚)(?=\s|\d|$)|^\d{1,2}\s*月\s*\d{1,2}\s*日|^\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}")
# 「今天」「昨天」后面跟着空格、钟点或什么也没有才是时间：「今天去爬山」是正文


RULE_SHARE = 0.8  # 一行（一列）这么多都是边：是一条贯穿的线
RIM = 3  # 贴着左右两边这么几点是窗口的边框，不拿来找图


def find_images(crop: np.ndarray, text_px: list[tuple[float, float, float, float]], scale: float) -> list[tuple]:
    """区域里的图片（像素框）：边缘多、够大、里面基本没有字、不是整块区域本身。"""
    g = cv2.cvtColor(crop[:, :, :3], cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    edges = cv2.Canny(g, 40, 120)
    for tx, ty, tw, th in text_px:
        # 坐在空白底上的字（图片正上方的名字）不算边：会和图片连成一块，图片框就把名字包进去了。
        # 图片里印着的字不抹：抹掉一横条会把图片切成两半
        x0, x1, top = max(0, int(tx)), int(tx + tw), max(0, int(ty) - 4)
        above = edges[top:max(top, int(ty) - 1), x0:x1]
        if above.size == 0 or above.mean() < 0.1 * 255:
            edges[max(0, int(ty) - 1):int(ty + th) + 2, max(0, x0 - 1):x1 + 2] = 0
    # 贯穿整块的长直线（窗口边框、一条条动态之间的分隔线）不是哪张图的边：挨着它的图会和它连成一整块被丢掉
    edges[(edges > 0).mean(axis=1) > RULE_SHARE] = 0
    edges[:, (edges > 0).mean(axis=0) > RULE_SHARE] = 0
    rim = max(1, round(RIM * scale))  # 窗口自己的边：半透明，明暗跟着背后的画面变，断断续续的不到 RULE_SHARE，也会把图连成一片
    edges[:, :rim] = edges[:, -rim:] = 0
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    side, area = MIN_IMAGE * scale, crop.shape[0] * crop.shape[1]
    out = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w < side or h < side or w * h > 0.8 * area or g[y:y + h, x:x + w].std() < 12:
            continue
        # 横跨整个区域：是区域边上切断的半条消息（头像、名字、引用框连成一片），聊天里的图片左边总有头像那一列
        if w >= 0.95 * crop.shape[1]:
            continue
        covered = sum(max(0, min(x + w, tx + tw) - max(x, tx)) * max(0, min(y + h, ty + th) - max(y, ty))
                      for tx, ty, tw, th in text_px)
        if covered < 0.15 * w * h and not fancy_bubble(g, (x, y, w, h), text_px):  # 字占得多的是气泡、卡片，不是图片
            out.append((x, y, w, h))
    return out


def fancy_bubble(g: np.ndarray, box: tuple, text_px: list[tuple]) -> bool:
    """带花纹的个性气泡（QQ 会员的黄色气泡）：边上的花纹让它边缘多、字又只占一小块，像张图片。
    分法（用户的观察）：气泡里是正常大小、连成长句的字，字背后是一整片纯色；照片、拍屏幕的图字背后有明暗。"""
    x, y, w, h = box
    hs = [th for _, _, _, th in text_px]
    if not hs:
        return False
    line = float(np.median(hs))
    long = [t for t in text_px if x <= t[0] and t[0] + t[2] <= x + w and y <= t[1] and t[1] + t[3] <= y + h
            and t[3] >= SMALL_PRINT * line and t[2] >= LONG_LINE * t[3]]
    if len(long) < 2:  # 一行字可能是视频封面、海报上的标题：只有一句长话的带花纹气泡还是当图片
        return False
    x0, y0 = int(min(t[0] for t in long)), int(min(t[1] for t in long))
    x1, y1 = int(max(t[0] + t[2] for t in long)), int(max(t[1] + t[3] for t in long))
    fill = float(np.median(g[y0:y1, x0:x1]))  # 几句话所在的那一片的主色：气泡里是气泡的底色（字的笔画只占一小部分）
    for tx, ty, tw, th in long:  # 每一句字的上下各一条（字和字之间的空白）：纯色、又是整个框的主色，就是气泡
        pad = max(2, int(0.25 * th))
        strips = [g[max(0, int(ty) - 2 * pad):max(0, int(ty) - pad), int(tx):int(tx + tw)],
                  g[int(ty + th) + pad:int(ty + th) + 2 * pad, int(tx):int(tx + tw)]]
        strips = [st for st in strips if st.size]
        if not strips or max(float(st.std()) for st in strips) > FLAT:
            return False
        if any(abs(float(st.mean()) - fill) > 3 * FLAT for st in strips):  # 和这一片主色不同：画面上的一条色带
            return False
    return True


LONG_LINE = 8  # 一句字比字高长这么多倍：是连成句子的一行（气泡里的话），不是图里的零碎字
FLAT = 6  # 字上下那一条的明暗起伏（灰度标准差）不超过这么多：是纯色的底（气泡），照片里有起伏
SMALL_PRINT = 0.8  # 比一般字行矮这么多的字：截图里印着的字（文档、表格、统计页），聊天的字不会这么小
SMALL_LINES = 3  # 连着这么多行才算一张截图：一两行小字可能是名字、时间、注脚
SHORT_PIECE = 12  # 并排的几段字都不比这么多个字高宽：表格的格子、统计页的「标签  数值」
COLUMN_GAP = 2  # 并排的两段字中间空出这么多个字高：分成左右两列（「5-hour limit      Resets at 3:50 PM」）。
# 聊天的一行被认成两段（中间夹着表情）时两段是挨着的


BOARD_NEAR = 14  # 和图的底色差这么多色阶以内：还是这张图的底板
BOARD_FILL = 0.5  # 一行（一列）里这么多像素是底板色：还在图里（有字的那几行也有一大半是底色）


def grow(r: list[float], crop: np.ndarray, line: float, panel: np.ndarray | None = None) -> list[float]:
    """把图框 r（像素 [左, 上, 右, 下]）顺着它的底色往外长到底板的边上。底色和聊天背景 panel 分不开时不长。"""
    h, w = crop.shape[:2]
    x0, y0, x1, y1 = max(0, int(r[0])), max(0, int(r[1])), min(w, int(r[2]) + 1), min(h, int(r[3]) + 1)
    if x1 <= x0 or y1 <= y0:
        return r
    px = crop[y0:y1, x0:x1, :3].reshape(-1, 3).astype(np.int16)
    board = np.median(px, axis=0)
    if panel is not None and np.abs(board - panel).max() <= 3 * BOARD_NEAR:
        return r

    def fill(a: np.ndarray) -> float:
        return float((np.abs(a[..., :3].astype(np.int16) - board).max(axis=-1) <= BOARD_NEAR).mean()) if a.size else 0.0

    limit = int(30 * line)
    for _ in range(limit):
        grew = False
        if y0 > 0 and fill(crop[y0 - 1, x0:x1]) >= BOARD_FILL:
            y0, grew = y0 - 1, True
        if y1 < h and fill(crop[y1, x0:x1]) >= BOARD_FILL:
            y1, grew = y1 + 1, True
        if x0 > 0 and fill(crop[y0:y1, x0 - 1]) >= BOARD_FILL:
            x0, grew = x0 - 1, True
        if x1 < w and fill(crop[y0:y1, x1]) >= BOARD_FILL:
            x1, grew = x1 + 1, True
        if not grew:
            break
    return [float(x0), float(y0), float(x1), float(y1)]


def small_print(boxes: list, line: float, images: list[tuple], crop: np.ndarray | None = None) -> list[tuple]:
    """按字的样子找文字截图（像素框）：find_images 找不到它们（图里字多，像气泡；深色截图贴在深色气泡上连边都找不出来）。
    截图里的字认出来是一小段一小段的（用户的观察）：字比聊天的小一圈，或者一行里并排好几段短字（表格、统计页）；
    聊天气泡里是连成一大段的长句，一行只有一段。连着几行都是这样、中间没夹着正常的字，围起来就是一张图。"""
    if not line:
        return []

    def taken(b) -> bool:
        return any(x - 2 <= b.x and b.x + b.w <= x + w + 2 and y - 2 <= b.y and b.y + b.h <= y + h + 2
                   for x, y, w, h in images)

    free = [b for b in boxes if not taken(b)]
    rows: list[list] = []  # 同一行（中线差不到半行）的几段
    for b in sorted(free, key=lambda b: b.y + b.h / 2):
        if rows and abs((b.y + b.h / 2) - (rows[-1][0].y + rows[-1][0].h / 2)) <= 0.5 * line:
            rows[-1].append(b)
        else:
            rows.append([b])
    def columns(r: list) -> bool:
        r = sorted(r, key=lambda b: b.x)
        gaps = [b.x - (a.x + a.w) for a, b in itertools.pairwise(r)]
        return len(r) >= 2 and max(gaps) >= COLUMN_GAP * line and all(b.w < SHORT_PIECE * line for b in r)

    side_by_side = {id(b) for r in rows if columns(r) for b in r}
    pieces = sorted((b for b in free if b.h < SMALL_PRINT * line or id(b) in side_by_side), key=lambda b: b.y)
    normal = [b for b in free if not (b.h < SMALL_PRINT * line or id(b) in side_by_side)]
    groups: list[list] = []
    for b in pieces:
        g = groups[-1] if groups else None
        if g:
            bottom = max(c.y + c.h for c in g)
            left, right = min(c.x for c in g), max(c.x + c.w for c in g)
            between = any(bottom <= n.y + n.h / 2 <= b.y and n.x < right and n.x + n.w > left for n in normal)
            near = b.x < right + 12 * line and b.x + b.w > left - 12 * line  # 并排的几列也是同一张图
            if b.y - bottom <= 2.5 * line and not between and near:
                g.append(b)
                continue
        groups.append([b])
    pad = 0.3 * line
    out = []
    for g in groups:
        if len({round(c.y / (0.5 * line)) for c in g}) < SMALL_LINES:  # 同一行认成几段的只算一行
            continue
        x, y = min(c.x for c in g) - pad, min(c.y for c in g) - pad
        out.append([max(0.0, x), max(0.0, y), max(c.x + c.w for c in g) + pad, max(c.y + c.h for c in g) + pad])

    # 字只找到了图的一部分（中间几行加粗的小标题字稍大、最上面的标题），图本身是一块底色统一的板子（白卡片、深色面板）：
    # 顺着同样的底色往外长，碰到气泡、聊天背景就停；长完重叠的是同一张图，合起来
    if crop is not None and crop.size:
        # 底板和聊天背景差不多（深色截图贴在深色面板上）：长出去就把旁边的消息也吞了，不长
        panel = np.median(crop[::4, ::4, :3].reshape(-1, 3).astype(np.int16), axis=0)
        out = [grow(r, crop, line, panel) for r in out]
    merged: list[list[float]] = []
    for r in sorted(out, key=lambda r: r[1]):
        m = next((m for m in merged if min(m[2], r[2]) > max(m[0], r[0]) and min(m[3], r[3]) > max(m[1], r[1])), None)
        if m:
            m[:] = [min(m[0], r[0]), min(m[1], r[1]), max(m[2], r[2]), max(m[3], r[3])]
        else:
            merged.append(r)
    return [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in merged]


INK = 24  # 和底板差这么多色阶：是东西（头像、名字的笔画），不是底板
CJK = re.compile(r"[\u4e00-\u9fff]")  # 汉字
FRAMED = 0.75  # 小方块最外面一圈这么多是满的：有底色或边框的头衔、等级
BADGE_CHARS = 3  # 等级图标单独认出来最多这么几个字符（LV5、Lv12 认成「LV1」）
STICKER = "[表情]"  # 只发了一个小表情：不够图片大，也没有字
STICKER_MAX = 5  # 名字下面画着的东西没认出字时按大小分：不到这么多个字高是表情，再大就是图片（带字的照片、大图）
TIME_TAIL = re.compile(r"[\s\d/:年月日-]*\d{1,2}:\d{2}(:\d{2})?$")  # 名字末尾的日期、时间
ME = "我"  # 右边头像发的消息（自己发的）前面写这个
THEM = "对方"  # 左边头像旁边没有名字（私聊不显示名字）时写这个：每条消息都有名字


def name_slot(b: Block, a: Block, side: str, lh: float) -> bool:
    """b 在头像 a 的名字位置上：紧挨着头像（左边头像在它右边，右边头像在它左边），和头像顶部齐平。"""
    if not a.y - lh / 2 <= b.y + b.h / 2 <= a.y + max(a.h / 2, lh):  # 小头像（楼中楼）旁边的名字中线可能比头像中线还低
        return False
    if side == "left":
        return a.x + a.w - lh / 2 <= b.x <= a.x + a.w + 1.5 * lh
    return a.x - 1.5 * lh <= b.x + b.w <= a.x + lh / 2


def messages(blocks: list[Block], avatars: list[tuple[Block, str]], lh: float,
             bare: Callable[[Block, Block, str], bool] | None = None,
             drawn: Callable[[Block, str, float, float], float] | None = None,
             tag: Callable[[Block], bool] | None = None) -> tuple[list[Block], list[Block]]:
    """按头像分消息：一个头像是一条消息的开头，到下一个头像（哪边都算）之前、排在它旁边的字和图都是这一条
    （名字、气泡里的每一行、图片）。右边的头像是自己：前面写「我」。头像上认出的字不要。
    返回（消息，不属于任何头像的段）。"""
    owned: dict[int, list[Block]] = {i: [] for i in range(len(avatars))}
    loose: list[Block] = []
    # 一行一行、从左到右：图片下面的字要等图片先归了这条才算挨着；「管理员」标签后面的名字要等标签先归了这条
    for b in reading_order(blocks):
        cx, cy = b.x + b.w / 2, b.y + b.h / 2
        if any(a.x <= cx <= a.x + a.w and a.y <= cy <= a.y + a.h for a, _ in avatars):
            continue
        i = max((k for k, (a, _) in enumerate(avatars) if a.y - lh <= b.y), default=None)
        if i is not None:
            a, side = avatars[i]
            reach = AVATAR_REACH * max(lh, FACE_LINE * a.h)  # 画面上图多时，图里的小字会把行高拉低：再按头像大小量一次
            ok = (a.x + a.w - lh / 2 <= b.x <= a.x + a.w + reach if side == "left"
                  else a.x - reach <= b.x + b.w <= a.x + lh / 2)
            # 动态、评论的版式：名字在头像右边，正文和图片在头像正下方、和头像左边（右边的头像看右边）对齐
            below = b.y >= a.y + a.h - lh / 2
            ok = ok or (below and (abs(b.x - a.x) <= lh if side == "left" else abs(b.x + b.w - a.x - a.w) <= lh))
            # 和这条消息里的字在同一行、排在它外侧的（名字后面的「管理员」标签）也是这一条的
            ok = ok or any(abs((p.y + p.h / 2) - (b.y + b.h / 2)) <= lh / 2
                           and (b.x >= p.x + p.w if side == "left" else b.x + b.w <= p.x) for p in owned[i])
            # 离这条消息上一块太远的不算（最后一个头像不能把下面隔得老远的东西都吞进来）
            if ok and (not owned[i] or b.y - max(p.y + p.h for p in owned[i]) <= BUBBLE_GAP * lh):
                owned[i].append(b)
                continue
        loose.append(b)
    # 名字前面有头衔（QQ「LV26 AI人才 狐冷冷」）：名字被挤得离头像远，出了名字的位置。和这条消息名字行上的字同一行、
    # 紧挨在后面的，还是这条的（不然头衔没人陪着，被当成名字，真名字丢了）
    for b in list(loose):
        if tag is None or tag(b):  # 只认领名字（没有底色的）；头衔、图标认成的字（「è」）不认领
            continue
        for i, (a, side) in enumerate(avatars):
            mid = b.y + b.h / 2
            if (bare is None or bare(b, a, side)) and any(
                    tag(p) and abs(p.y + p.h / 2 - mid) <= lh / 2 and p.y <= a.y + a.h / 2
                   and (-lh / 2 <= b.x - (p.x + p.w) <= lh if side == "left" else -lh / 2 <= p.x - (b.x + b.w) <= lh)
                   for p in owned[i]):  # 贴着头衔（字框还会重叠一两个像素）也算
                owned[i].append(b)
                loose.remove(b)
                break
    # 截图只认出里面一小块、够不着头像的：这个头像旁边什么都没有，到下一个头像之前的图就是它发的，框补到头像边上
    for i, (a, side) in enumerate(avatars):
        end = avatars[i + 1][0].y if i + 1 < len(avatars) else float("inf")
        part = [b for b in loose if b.kind == "image" and a.y - lh <= b.y < end and b.y <= a.y + a.h * PART_NEAR]
        if owned[i] or not part:
            continue
        x, y = min(b.x for b in part), min(a.y, *(b.y for b in part))
        right, bottom = max(b.x + b.w for b in part), max(b.y + b.h for b in part)
        x, right = (min(x, a.x + a.w), right) if side == "left" else (x, max(right, a.x))
        words = " ".join(w for b in part if (w := b.text.removeprefix(IMAGE).strip()))
        owned[i].append(Block("image", f"{IMAGE} {words}".strip(), x, y, round(right - x, 1), round(bottom - y, 1)))
        loose = [b for b in loose if b not in part]
    out = []
    for i, (a, side) in enumerate(avatars):
        parts = reading_order(owned[i])
        if not parts:
            continue
        # 每条都是「名字 + 内容」，名字一定有：右边是自己，一律「我」（显示了自己的昵称也换成「我」）；
        # 左边是头像旁边名字位置上的字，那里没有字（微信私聊不显示名字）就写「对方」
        # bare(字, 头像, 哪边)：字直接写在底上（名字），不是在气泡里（微信私聊的气泡顶和头像顶齐平，第一句话也在名字的位置上）
        # 名字行：和头像顶部齐平、从名字的位置开始的那一行。行里直接写在底上的字是名字；
        # 带底色的小标签（「管理员」「群主」、等级）是头衔，不算名字也不算内容
        row: list[Block] = []
        if parts[0].kind == "text" and name_slot(parts[0], a, side, lh):
            mid = parts[0].y + parts[0].h / 2
            row = [p for p in parts if p.kind == "text" and abs(p.y + p.h / 2 - mid) <= lh / 2]
        titles = [p for p in row if tag is not None and tag(p)]
        names = [p for p in row if p not in titles and (bare is None or bare(p, a, side))]
        # 名字只取最前面紧挨着的那一段：B站回复「名字 [LV5] 内容」写在一行，标签、空档后面的是内容
        lead: list[Block] = []
        for p in sorted(row, key=lambda p: p.x if side == "left" else -p.x):
            if p in titles or p not in names or (lead and abs(p.x - (lead[-1].x + lead[-1].w)) > lh):
                if lead:
                    break
                continue
            lead.append(p)
        said_on_row = [p for p in row if p not in lead and p not in titles and lead
                       and (p.x > lead[-1].x if side == "left" else p.x < lead[-1].x)]
        names = lead
        row = [p for p in row if p not in said_on_row]
        if not names and row and titles and len(titles) == len(row):
            names = row  # 名字栏里只有头衔、没写名字（空白昵称只显示「LV32」）：拿头衔当名字，每条都有名字、同一个人每次一样
        named = bool(names)
        body = [p for p in parts if p not in row] if named else parts
        stamps = [m.group(0) for p in body if p.kind == "text" and (m := META.match(p.text.strip()))]
        when = stamps[-1] if stamps else ""  # 发布时间在一条的最下面：正文开头写的日期（「2027年1月1日起…」）不算
        body = [p for p in body if p.kind == "image" or not META.match(p.text.strip())]  # 发布时间、点赞数那一行
        if len(body) > 1:  # 内容里单独一个字的行：引用框角上的图标认成的「不」
            body = [p for p in body if p.kind == "image" or len(p.text.strip()) > 1] or body
        if not body and named and drawn is not None:
            # 名字下面画着东西、却没认出字也没认出图片：按大小分（用户的规则：表情很小，图片大得多，内容上分不出来）。
            # 照片里印满了字（拍的文档）时，字盖住大半，find_images 当成气泡不算图片，就走到这里。
            # drawn(头像, 哪边, 上, 下) = 画着的东西多高（点）
            top = max(p.y + p.h for p in row)
            later = [b.y for b, _ in avatars[i + 1:] if b.y > top]
            tall = drawn(a, side, top, min(later) if later else top + 20 * lh)  # 最后一条：量到区域底边（画面外的切掉了）
            if tall:
                big = tall >= STICKER_MAX * lh
                body = [Block("image", IMAGE if big else STICKER, row[0].x, round(top, 1),
                              round((tall if big else 2 * lh), 1), round((tall if big else 2 * lh), 1))]
        small = [p for p in body if p.kind == "text" and p.h < SMALL_TEXT * a.h]
        if len(small) >= SMALL_LINES and len(small) > sum(p.kind == "text" for p in body) / 2:
            # 大半是比聊天小得多的字：是一张截图、信息图（底色和聊天的底一样，找不出边）。只留认得出的大字
            x, y = min(p.x for p in body), min(p.y for p in body)
            right, bottom = max(p.x + p.w for p in body), max(p.y + p.h for p in body)
            words = caption([(p.text, p.y) for p in body if p.kind == "text" and p not in small])
            body = [Block("image", words, x, y, round(right - x, 1), round(bottom - y, 1))]
        if not body:  # 只有名字、没有内容（消息被区域边切掉了）：不成一条
            continue
        who = ME if side == "right" else " ".join(p.text for p in sorted(names, key=lambda p: p.x)) if named else THEM
        who = TIME_TAIL.sub("", who).strip() or who  # 名字后面跟着的发送时间（「李四 10-31 18:14:24」）
        kind = "image" if len(body) == 1 and body[0].kind == "image" else "text"
        x, y = min(p.x for p in parts), min(p.y for p in parts)
        right, bottom = max(p.x + p.w for p in parts), max(p.y + p.h for p in parts)
        pics = tuple((p.x, p.y, p.w, p.h) for p in body if p.kind == "image")
        out.append(Block(kind, "\n".join(p.text for p in body), x, y, round(right - x, 1), round(bottom - y, 1), who, pics,
                         when))
    return out, loose


LONE_ALIGN = 0.3  # 单个字和别的字左边（或右边）差不到这么多个字高：排在同一列里，是字
LONE_REACH = 3  # 上下这么多个字高以内找同一列的字


def lone_icon(b: TextBox, boxes: list[TextBox], line: float) -> bool:
    """只有一个字、周围又没有字：多半是图标被认成了字（放大镜认成「Q」、菜单认成「三」、加号「+」）。
    认字的把握分不开（「Q」有 0.99），看位置：同一行紧挨着别的字（「G 编辑个性签名」的「G」），
    或者和上下的字左边 / 右边对齐（成员列表里叫「a」的人、右边气泡里的「好」）的才算字。
    只认两个字以上的邻居：侧边栏一列图标（「白」「#」）互相对齐，不能互相作证。"""
    if len(b.text.strip()) != 1:
        return False
    for c in boxes:
        if c is b or len(c.text.strip()) < 2:
            continue
        dx = max(0.0, max(b.x, c.x) - min(b.x + b.w, c.x + c.w))
        dy = max(0.0, max(b.y, c.y) - min(b.y + b.h, c.y + c.h))
        if abs((c.y + c.h / 2) - (b.y + b.h / 2)) <= line / 2 and dx <= line:
            return False
        aligned = min(abs(c.x - b.x), abs((c.x + c.w) - (b.x + b.w))) <= LONE_ALIGN * line
        if aligned and dy <= LONE_REACH * line:
            return False
    return True


def clear(boxes: list[TextBox]) -> list[TextBox]:
    """认得准的字；一个都没有就全要。"""
    return [b for b in boxes if b.score >= PRINT_SURE] or boxes


def words_in(crop: np.ndarray, scale: float, read: Callable[[np.ndarray], list[TextBox]],
             read_line: Callable[[np.ndarray], str] | None) -> list[TextBox]:
    """区域里的字：整屏认一遍，漏掉的语音时长补上。"""
    boxes = read(crop)
    if read_line is None:
        return boxes
    line = float(np.median([b.h for b in clear(boxes)])) if clear(boxes) else 16 * scale
    return voice_notes.recover(crop, boxes, find_avatars(crop, line), line, read_line)


def read_region(shot: np.ndarray, scale: float, region: tuple[float, float, float, float],
                read: Callable[[np.ndarray], list[TextBox]], skip: Callable[[str], bool] | None = None,
                read_line: Callable[[np.ndarray], str] | None = None,
                stamp: Callable[[str], bool] | None = None) -> list[Block]:
    """region：窗口内的区域（点）。read：认字（Ocr.read）。skip：不要的字（会变的时间，合段之前去掉：
    「3 分钟前」变了不能把整段变成新的）。stamp：哪些字是时间标签（聊天里单独占一行的时间），
    给了就作为 kind「time」的段一起返回。返回分栏、合段以后的段：一栏读完再读下一栏，栏里从上到下。"""
    rx, ry, rw, rh = region
    x0, y0 = max(0, int(rx * scale)), max(0, int(ry * scale))
    crop = shot[y0:int((ry + rh) * scale), x0:int((rx + rw) * scale)]
    if crop.size == 0:
        return []
    crop, boxes = voice_notes.settle(crop, words_in(crop, scale, read, read_line))
    boxes = text_lines.joined(crop, boxes)
    # 只有一个字、又比一般的字行高出一大截的：多半是头像、图标被认成了字（圆角头像常认成「0」）
    # 行高只按认得准的字量：缩小的截图里一堆碎字会把它拉低，头像就显得太大、整段消息都读不出来
    line = float(np.median([b.h for b in clear(boxes)])) if boxes else 0
    boxes = [b for b in boxes if not (len(b.text.strip()) <= 1 and b.h > 1.5 * line)]
    # 「153条新消息」这种浮着的按钮不是消息。先去掉它再看单字：按钮前面的箭头图标（认成「人」）挨着它，会被当成字留下
    boxes = [b for b in boxes if not CHROME.match(b.text.strip())]
    # 会变的字（时间、未读数「87」）也先拿掉再看单字：「↓87」按钮的箭头（认成「V」）挨着「87」，会被当成字留下
    changing = [b for b in boxes if skip is not None and skip(b.text)]
    boxes = [b for b in boxes if b not in changing]
    # 先放一边，不是扔掉：在头像旁边名字位置上的是名字（单字「G」、认成「80」的「∞」），不是图标、计数
    lone = [b for b in boxes if lone_icon(b, boxes, line)] + changing
    boxes = [b for b in boxes if b not in lone]
    text_px = [(b.x, b.y, b.w, b.h) for b in boxes]
    images = find_images(crop, text_px + [(b.x, b.y, b.w, b.h) for b in lone], scale)  # 时间也不算图片里的字之前先找
    found = list(images)  # 按边找到的：行高照以前一样算（文字截图里的小字也算进去）
    # 居中、单独占一行的时间标签先留出来：上下挨着截图时会被并进图里，这一段是哪天就不知道了
    centred = [] if stamp is None else [
        b for b in boxes if stamp(b.text) and abs(b.x + b.w / 2 - crop.shape[1] / 2) <= line
        and not any(o is not b and o.y < b.y + b.h and b.y < o.y + o.h for o in boxes)]
    boxes = [b for b in boxes if b not in centred]
    images += small_print(boxes, line, images, crop)  # 文字截图：找不出边，但字小、或者分成左右几列

    def in_image(a: tuple) -> bool:
        """图片里的花纹不是头像；和图片框一样大的是它本身（大截图里的头像也够图片的大小），留给头像去挑。"""
        return any(x <= a[0] and y <= a[1] and a[0] + a[2] <= x + w and a[1] + a[3] <= y + h and w * h > 1.5 * a[2] * a[3]
                   for x, y, w, h in images)

    faces = [Block("image", "", round((x0 + x) / scale, 1), round((y0 + y) / scale, 1), round(w / scale, 1),
                   round(h / scale, 1)) for x, y, w, h in find_avatars(crop, line or 16 * scale) if not in_image((x, y, w, h))]

    def inside(b: TextBox, img: tuple) -> bool:  # 整行都在图片里：只是压着图片边的（图片正上方的名字）不算
        x, y, w, h = img
        return x - 2 <= b.x and b.x + b.w <= x + w + 2 and y - 2 <= b.y and b.y + b.h <= y + h + 2

    unsure = {b.text for b in boxes if b.score < PRINT_SURE}
    # 图片里印着的字（表情包上的「哈哈哈」）是图片的一部分：跟在「[图片]」后面，不单独算一段
    blocks = [Block("text", b.text, round((x0 + b.x) / scale, 1), round((y0 + b.y) / scale, 1),
                    round(b.w / scale, 1), round(b.h / scale, 1)) for b in boxes if not any(inside(b, i) for i in images)]
    for img in images:
        x, y, w, h = img
        words = caption(legible([b for b in boxes if inside(b, img)], unsure))
        blocks.append(Block("image", words, round((x0 + x) / scale, 1),
                            round((y0 + y) / scale, 1), round(w / scale, 1), round(h / scale, 1)))
    cuts = [(x0 + x) / scale for x in separators(crop, scale)]
    # 切出来的一栏一个字都没有（只剩一列头像）：这条不是分栏线，是长气泡的边。头像和它的名字、消息不能分开
    # 头像上印的字不算：靠右对齐的几张图右边缘连成一条线，哪次认出了头像上的字，哪次就会把头像那一列切走
    outside = [t for t in boxes if not any(in_box(((x0 + t.x) / scale, (y0 + t.y) / scale, t.w / scale, t.h / scale),
                                                  (f.x, f.y, f.w, f.h)) for f in faces)]
    while True:
        edges_pt = [rx, *cuts, rx + rw]
        empty = [k for k, (a, b) in enumerate(itertools.pairwise(edges_pt))
                 if not any(a <= (x0 + t.x + t.w / 2) / scale < b for t in outside)]
        if not empty or not cuts:
            break
        k = empty[0]
        cuts.pop(k if k < len(cuts) else k - 1)
    columns: list[list[Block]] = [[] for _ in range(len(cuts) + 1)]
    for b in blocks:
        columns[sum(b.x + b.w / 2 >= c for c in cuts)].append(b)
    column_faces: list[list[Block]] = [[] for _ in columns]
    for f in faces:
        column_faces[sum(f.x + f.w / 2 >= c for c in cuts)].append(f)
    singles = [Block("text", b.text, round((x0 + b.x) / scale, 1), round((y0 + b.y) / scale, 1),
                     round(b.w / scale, 1), round(b.h / scale, 1)) for b in lone]
    bounds = list(itertools.pairwise([rx, *cuts, rx + rw]))
    # 一行字多高：文字截图里的字也算（收进图片以前就是这么算的）。只拿掉它们，行高变大，名字、表情的尺子跟着变，
    # 别处的消息会读成另一个样子（拍屏幕的照片从「[图片]」变成了一行字）
    heights = [b.h / scale for b in clear([b for b in boxes if not any(inside(b, i) for i in found)])]
    lh = float(np.median(heights)) if heights else 20.0

    def ground(b: Block) -> np.ndarray:  # 字背后的底色：字框里的中位色（笔画只占一小部分）；气泡里是气泡色，名字是底板色
        px, py = int(b.x * scale) - x0, int(b.y * scale) - y0
        area = crop[max(0, py):py + max(1, int(b.h * scale)), max(0, px):px + max(1, int(b.w * scale))]
        return np.median(area.reshape(-1, area.shape[-1]), axis=0) if area.size else np.zeros(3)

    def filled(upper: Block, lower: Block) -> bool:  # 两行之间（对着下面那行的左半边）每一行都是下面那行的底色
        top, bottom = int((upper.y + upper.h) * scale) - y0, int(lower.y * scale) - y0
        left = int(max(upper.x, lower.x) * scale) - x0
        right = int(min(upper.x + upper.w, lower.x + lower.w / 2) * scale) - x0
        if bottom <= top or right - left < 4:
            return bottom <= top
        rows = np.median(crop[max(0, top):bottom, max(0, left):right].astype(np.int16), axis=1)
        return bool(np.all(np.abs(rows - ground(lower)).max(axis=1) <= SAME_GROUND))

    # 每一栏自己的底板颜色（这一栏里最多的那种）：会话列表的底色和聊天区不一样，拿整块的算会把列表当成一个大气泡
    edges = [0, *(int(c * scale) - x0 for c in cuts), crop.shape[1]]
    panels = [np.median(crop[:, a:b].reshape(-1, crop.shape[-1]), axis=0) for a, b in itertools.pairwise(edges)]
    def ink(x: float, y: float, w: float, h: float, panel: np.ndarray, level: float = INK) -> np.ndarray:
        """(x, y, w, h)（点）这块里哪些像素不是底板色：深色头像的头发和底板差不多，脸、轮廓总和底板不一样。"""
        px, py = max(0, int(x * scale) - x0), max(0, int(y * scale) - y0)
        area = crop[py:max(py, int((y + h) * scale) - y0), px:max(px, int((x + w) * scale) - x0)].astype(np.int16)
        return np.abs(area - panel).max(axis=2) > level if area.size else np.zeros((0, 0), bool)

    def more_faces(avatars: list[tuple[Block, str]], panel: np.ndarray) -> list[tuple[Block, str]]:
        """顺着头像那一列往下找：深色头像和底板分不清边，轮廓拼不成一块，但它在这一列、这么大、和底板不一样。"""
        found = list(avatars)
        for side in ("left", "right"):
            mine = [a for a, s in avatars if s == side]
            if not mine:
                continue
            size, ax = float(np.median([a.w for a in mine])), mine[0].x
            rows = ink(ax, ry, size, rh, panel).mean(axis=1) > 0.05 if size > 0 else np.zeros(0, bool)
            gap = int(3 * scale)  # 深色头发那几行几乎和底板一样：断开两三行还算同一个头像
            filled = rows.copy()
            on_at = np.flatnonzero(rows)
            for a, b in itertools.pairwise(on_at):
                if 1 < b - a <= gap:
                    filled[a:b] = True
            start = None
            for k, on in enumerate([*filled, False]):
                if on and start is None:
                    start = k
                elif not on and start is not None:
                    top, h = ry + start / scale, (k - start) / scale
                    start = None
                    edge = top <= ry + 1 or top + h >= ry + rh - 1  # 被区域边切掉一半的头像
                    if not (0.6 * size <= h <= 1.4 * size or (edge and h >= 0.3 * size)):
                        continue
                    face = Block("image", "", ax, round(top, 1), size, round(h, 1))
                    if not any(f.y < face.y + face.h and face.y < f.y + f.h for f, s in found if s == side):
                        found.append((face, side))
        return sorted(found, key=lambda t: t[0].y)

    def read_name(a: Block, side: str, panel: np.ndarray) -> Block | None:
        """头像旁边名字的位置上有笔画、却没认出字：把那一行单独拿出来认（整窗认时漏掉的「∞」）。"""
        top, h = a.y - lh / 2, 2 * lh
        if side == "left":
            left, width = a.x + a.w + 1, min(12 * lh, rx + rw - a.x - a.w - 1)
        else:
            width = min(12 * lh, a.x - rx - 1)
            left = a.x - 1 - width
        m = ink(left, top, width, h, panel)
        if m.size == 0:
            return None
        on = [k for k, r in enumerate(m.any(axis=1)) if r]
        if not on:
            return None
        first = on[0]
        last = first
        while last + 1 < len(m) and m[last + 1].any():
            last += 1
        if (last - first + 1) / scale > 1.3 * lh or last + 1 >= len(m):  # 比一行字高、一直连到下面：是气泡、图片，不是名字
            return None
        cols = [k for k, c in enumerate(m[first:last + 1].any(axis=0)) if c]
        near = cols[0] if side == "left" else cols[-1]
        if abs((near if side == "left" else len(m[0]) - near) / scale) > 1.5 * lh:  # 不挨着头像：不在名字的位置上
            return None
        keep = [cols[0]]  # 名字后面隔得老远的（时间、标签）不要
        for c in cols[1:]:
            if c - keep[-1] > 2 * lh * scale:
                break
            keep.append(c)
        bx, by = left + keep[0] / scale, top + first / scale
        bw, bh = (keep[-1] - keep[0] + 1) / scale, (last - first + 1) / scale
        px, py = int(bx * scale) - x0, int(by * scale) - y0
        piece = crop[max(0, py - 2):py + int(bh * scale) + 2, max(0, px - 2):px + int(bw * scale) + 2]
        if piece.size == 0:
            return None
        f = max(1, round(48 / max(piece.shape[0], 1)))  # 放大到一行字四五十像素高再认
        piece = cv2.copyMakeBorder(cv2.resize(piece, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC),
                                   16, 16, 16, 16, cv2.BORDER_REPLICATE)
        text = read_line(piece) if read_line is not None else ""
        return Block("text", text, round(bx, 1), round(by, 1), round(bw, 1), round(bh, 1)) if text else None

    def bare(b: Block, a: Block, side: str) -> bool:
        """b 直接写在底上：字背后的颜色和紧贴着头像边的那一小条一样（底板，或者会话列表里选中那一行的高亮）。
        气泡离头像总还隔着几点底板：气泡里的字背后是气泡色，对不上。"""
        left = a.x + a.w + 1 if side == "left" else a.x - 4
        px, py = max(0, int(left * scale) - x0), max(0, int(b.y * scale) - y0)
        gap = crop[py:py + max(1, int(b.h * scale)), px:px + max(1, int(3 * scale))]
        if gap.size == 0:
            return True
        # 字背后的颜色：把字框往外放一圈再取中位色（「∞」这种小字，字框里几乎全是笔画）
        pad = lh / 3
        px, py = max(0, int((b.x - pad) * scale) - x0), max(0, int((b.y - pad) * scale) - y0)
        around = crop[py:int((b.y + b.h + pad) * scale) - y0, px:int((b.x + b.w + pad) * scale) - x0]
        if around.size == 0:
            return True
        back = np.median(around.reshape(-1, around.shape[-1]), axis=0)
        # 浅色主题里白气泡和浅灰底只差十来个色阶：按「同一块底」的标准比，差一点就不是写在底上的名字
        return float(np.abs(np.median(gap.reshape(-1, gap.shape[-1]), axis=0) - back).max()) <= SAME_GROUND

    def reread(px0: int, px1: int, py: int, h: int) -> str:
        piece = crop[max(0, py - 2):py + h + 2, max(0, px0 - 2):px1 + 2]
        if piece.size == 0 or read_line is None:
            return ""
        f = max(1, round(48 / max(piece.shape[0], 1)))
        piece = cv2.copyMakeBorder(cv2.resize(piece, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC),
                                   16, 16, 16, 16, cv2.BORDER_REPLICATE)
        return read_line(piece).strip()

    def split_row(b: Block) -> list[Block]:
        """名字行被认成了一整块：「名字 [LV5] 内容」（B站回复）、「名字 [LV5]」。中间那个等级图标是个带框或底色的小方块
        （最上面、最下面一排几乎是满的，字的笔画不会这样）：它前面是名字，后面是内容，各自单独再认一次。没有这种小方块就不切
        （「边伯贤 baekhyun」名字里本来就有空格）。"""
        px, py = max(0, int(b.x * scale) - x0), max(0, int(b.y * scale) - y0)
        ph, pw = max(1, int(b.h * scale)), max(1, int(b.w * scale))
        area = crop[py:py + ph, px:px + pw].astype(np.int16)
        if area.size == 0 or read_line is None:
            return [b]
        back = np.median(area.reshape(-1, area.shape[-1]), axis=0)
        mark = np.abs(area - back).max(axis=2) > 40
        segs: list[list[int]] = []
        for x in np.flatnonzero(mark.any(axis=0)):
            if segs and x - segs[-1][1] <= 0.15 * lh * scale:
                segs[-1][1] = int(x)
            else:
                segs.append([int(x), int(x)])

        def boxy(seg: list[int]) -> bool:
            m = mark[:, seg[0]:seg[1] + 1]
            rows = np.flatnonzero(m.any(axis=1))
            if len(rows) < 3 or seg[1] - seg[0] + 1 > 2 * lh * scale:
                return False
            fill = m[rows[0]:rows[-1] + 1].mean(axis=1)
            k = max(1, len(fill) // 4)
            wide = seg[1] - seg[0] + 1 >= 1.3 * len(fill)  # 图标是横长的；「日」「街」这种方方正正的字不是
            return wide and fill[:k].max() >= 0.7 and fill[-k:].max() >= 0.7

        def framed(seg: list[int]) -> bool:
            """最外面一圈（上下左右四条边）大多是满的：一个有底色或者有边框的小方块，是头衔、等级（用户的观察：它们有底色，
            名字没有）。字的外圈只有零星几笔（「红薯」29%，B站等级图标 82%）；「口」「国」外圈也满，但它们不横长，前面就排除了"""
            m = mark[:, seg[0]:seg[1] + 1]
            rows = np.flatnonzero(m.any(axis=1))
            m = m[rows[0]:rows[-1] + 1]
            return float(np.mean([m[0].mean(), m[-1].mean(), m[:, 0].mean(), m[:, -1].mean()])) >= FRAMED

        def words(seg: list[int]) -> bool:
            """这一段单独认出来是正经的字：是名字里连着写的几个字（「小红薯67EB4659」的「红薯」：薯顶上一横、
            红底下一横；「EBE7」：E 上下都是一横，形状都像个框），不是等级图标。等级、头衔都很短（用户的观察）：
            认出来是「LV5」「LVG」这种两三个字母数字，或者什么也认不出；有汉字、或者更长的，是名字里的字"""
            if framed(seg):
                return False  # 小方块就是头衔、等级：上面印着汉字（「作者」），或者小得认成了汉字（B站「LV6」认成「四」）也是
            text = re.sub(r"\s", "", reread(px + seg[0], px + seg[1] + 1, py, ph) or "")
            return bool(CJK.search(text)) or len(text) > BADGE_CHARS
        badges = [k for k, seg in enumerate(segs) if k > 0 and boxy(seg) and not words(seg)]
        if not badges:
            return [b]
        first = badges[0]
        last = first
        while last + 1 < len(segs) and last + 1 in badges:
            last += 1
        name = reread(px + segs[0][0], px + segs[first - 1][1] + 1, py, ph)
        if not name:
            return [b]
        out = [Block("text", name, b.x, b.y, round((segs[first - 1][1] + 1) / scale, 1), b.h)]
        if last + 1 < len(segs):
            a0, a1 = segs[last + 1][0], segs[-1][1]
            said = reread(px + a0, px + a1 + 1, py, ph)
            if said:
                out.append(Block("text", said, round(b.x + a0 / scale, 1), b.y, round((a1 - a0 + 1) / scale, 1), b.h))
        return out

    def drop_title(b: Block, panel: np.ndarray) -> Block:
        """名字行开头连着一块带底色的标签（「LV6 青铜」和名字被认成了一块）：标签是头衔，去掉，后面的单独认成名字。
        一列一列看底色（列里的中位色：笔画只占一小部分），从左边起连着不是底板色的那段就是标签。"""
        px, py = max(0, int(b.x * scale) - x0), max(0, int(b.y * scale) - y0)
        area = crop[py:py + max(1, int(b.h * scale)), px:px + max(1, int(b.w * scale))].astype(np.int16)
        if area.size == 0 or read_line is None:
            return b
        pill = np.abs(np.median(area, axis=0) - panel).max(axis=1) > 2 * SAME_GROUND  # 等级标签是暗灰底，只差二十来个色阶
        if not pill[: max(1, int(0.6 * lh * scale))].any():  # 认出的字框常比标签边宽出一两个像素
            return b
        end = 0
        while end < len(pill) and (pill[end] or pill[end:end + int(2 * scale)].any()):
            end += 1
        if end < 1.5 * lh * scale or end > len(pill) - lh * scale:  # 太窄不是标签；占了整行就没有名字了
            return b
        if pill[end:].mean() > 0.5:  # 后面的字也不在底板上：整行都在气泡里（没有名字的私聊），不是标签加名字
            return b
        piece = crop[py:py + area.shape[0], px + end:px + area.shape[1]]
        f = max(1, round(48 / max(piece.shape[0], 1)))
        piece = cv2.copyMakeBorder(cv2.resize(piece, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC),
                                   16, 16, 16, 16, cv2.BORDER_REPLICATE)
        text = read_line(piece).strip()
        if not text:
            return b
        return Block("text", text, b.x, b.y, b.w, b.h)  # 位置照旧占着整行开头：它还是这一行的名字

    def drawn(a: Block, side: str, top: float, bottom: float, panel: np.ndarray) -> float:
        """头像旁边、名字下面这一块（到下一个头像为止）画着的东西（气泡、表情、图片）有多高（点）；没画东西 = 0。"""
        left = a.x + a.w + 1 if side == "left" else a.x - 1 - 6 * lh
        m = ink(left, top + 2, 6 * lh, max(0.0, bottom - top - 4), panel, 2 * SAME_GROUND)  # 深灰气泡只比底板亮二十来个色阶
        if m.size == 0 or m.mean() <= 0.05:
            return 0.0
        rows = np.flatnonzero(m.mean(axis=1) > 0.05)
        return float((rows[-1] - rows[0] + 1) / scale) if len(rows) else 0.0

    def badge(b: Block) -> bool:
        """b 是个横长的小图标（等级「LV6」）：不比两个字宽、宽比高大，最上面和最下面一排几乎是满的（边框），字的笔画不会这样。"""
        if b.w > 2.2 * lh or b.w < 1.2 * b.h:
            return False
        px, py = max(0, int(b.x * scale) - x0), max(0, int(b.y * scale) - y0)
        area = crop[py:py + max(1, int(b.h * scale)), px:px + max(1, int(b.w * scale))].astype(np.int16)
        if area.size == 0:
            return False
        m = np.abs(area - np.median(area.reshape(-1, area.shape[-1]), axis=0)).max(axis=2) > 40
        rows = np.flatnonzero(m.any(axis=1))
        if len(rows) < 3:
            return False
        fill = m[rows[0]:rows[-1] + 1].mean(axis=1)
        k = max(1, len(fill) // 4)
        return bool(fill[:k].max() >= 0.7 and fill[-k:].max() >= 0.7)

    def tag(b: Block, panel: np.ndarray) -> bool:
        """b 是带底色的小标签（头衔「LV35」「管理员」）：字框里铺满了不是底板的颜色（名字只是细笔画写在底板上），
        而且这块底色和字差不多高；气泡的底色块上下还各留着一圈边，比字高出一大截。"""
        if badge(b):  # 横长、描了边的小框（B站的「LV6」）
            return True
        inside = ink(b.x + 2 / scale, b.y + 1 / scale, b.w - 4 / scale, b.h - 2 / scale, panel, SAME_GROUND)
        if inside.size == 0 or inside.mean() < 0.75:
            return False
        band = ink(b.x + b.w * 0.2, b.y - lh, b.w * 0.6, b.h + 2 * lh, panel, SAME_GROUND).mean(axis=1) > 0.5
        mid = len(band) // 2
        top = mid
        while top > 0 and band[top - 1]:
            top -= 1
        bottom = mid
        while bottom < len(band) and band[bottom]:
            bottom += 1
        return (bottom - top) / scale <= 1.35 * b.h

    def with_pictures(col: list[Block], mine: list[Block], panel: np.ndarray, lo: float,
                      hi: float) -> tuple[list[Block], list[Block]]:
        """头像旁边没认出来的图片补上，里面认出的碎字收进图片里。返回这一栏的块，和去掉了图片里那些的头像。"""
        column = outermost([a for a in mine if a.h >= 1.2 * lh], (lo + hi) / 2, lh)
        texts = [b for b in col if b.kind == "text"]
        found: list[tuple[Block, tuple]] = []  # 头像, 它旁边的图片框（点）
        for a, side in column:
            later = min((f.y for f, s in column if s == side and f.y >= a.y + a.h), default=None)
            box = picture_beside(crop, panel, ((a.x * scale) - x0, (a.y * scale) - y0, a.w * scale, a.h * scale), side,
                                 (lo * scale - x0, hi * scale - x0),
                                 [(b.x * scale - x0, b.y * scale - y0, b.w * scale, b.h * scale) for b in texts],
                                 None if later is None else later * scale - y0)
            if box is not None:
                found.append((a, ((box[0] + x0) / scale, (box[1] + y0) / scale, box[2] / scale, box[3] / scale)))
        # 截图里的小图标也像头像：落在别的头像那张图里的不算，它「旁边的图」也不要
        printed = [a for a in mine if any(a is not f and in_box((a.x, a.y, a.w, a.h), box) for f, box in found)]
        for a, (px, py, pw, ph) in found:
            if a in printed:
                continue
            over = [b for b in col if b.kind == "image" and b.x < px + pw and px < b.x + b.w and b.y < py + ph and py < b.y + b.h]
            if any(b.w * b.h >= 0.5 * pw * ph or not in_box((b.x, b.y, b.w, b.h), (px, py, pw, ph)) for b in over):
                continue  # 这张图已经找到了；只找到里面一小条的，换成整张
            inner = [b for b in texts if in_box((b.x, b.y, b.w, b.h), (px, py, pw, ph))]
            words = caption(legible(inner, unsure, SMALL_TEXT * a.h))
            picture = Block("image", words, round(px, 1), round(py, 1), round(pw, 1), round(ph, 1))
            col = [*(b for b in col if b not in inner and b not in over), picture]
        return col, [a for a in mine if a not in printed]

    said_all: list[Block] = []
    plain: list[Block] = []
    stamps = [Block("time", b.text, round((x0 + b.x) / scale, 1), round((y0 + b.y) / scale, 1),
                    round(b.w / scale, 1), round(b.h / scale, 1)) for b in centred]
    for col, panel, mine, (lo, hi) in zip(columns, panels, column_faces, bounds, strict=True):
        # 以头像为准：先找头像，再在头像旁边找名字，再找名字下面的内容。
        # 没有头像的（群公告、居中的系统提示）按字的位置合段
        col, mine = with_pictures(col, mine, panel, lo, hi)
        avatars = more_faces(avatar_column(mine, col, lo, hi, lh), panel)
        col = col + [b for b in singles if lo <= b.x + b.w / 2 < hi and any(name_slot(b, a, side, lh) for a, side in avatars)]
        for a, side in avatars:
            if read_line is not None and not any(name_slot(b, a, side, lh) for b in col):
                name = read_name(a, side, panel)
                if name is not None and not any(b.kind == "image" and in_box((name.x, name.y, name.w, name.h),
                                                                             (b.x, b.y, b.w, b.h)) for b in col):
                    col.append(name)  # 落在图片里的是图上的花纹，不是名字
        col = [drop_title(b, panel) if b.kind == "text" and any(name_slot(b, a, side, lh) for a, side in avatars) else b
               for b in col]
        col = [p for b in col for p in (split_row(b) if b.kind == "text" and any(name_slot(b, a, side, lh)
                                                                                for a, side in avatars) else [b])]
        said, loose = messages(col, avatars, lh, bare, functools.partial(drawn, panel=panel),
                               functools.partial(tag, panel=panel))
        said_all += said
        if stamp is not None:  # 一个头像都没认出来时，只有居中的才是聊天的时间标签（动态、评论的时间靠左跟着内容）
            loose = text_lines.whole_labels(loose, stamp, lh)
            times = [b for b in loose if b.kind == "text" and stamp(b.text)
                     and (avatars or abs(b.x + b.w / 2 - (lo + hi) / 2) <= lh)]
            stamps += [replace(b, kind="time") for b in times]
            loose = [b for b in loose if b not in times]  # 「昨天12:23」不是「昨天12」说了「23」
        plain += paragraphs(reading_order(loose), ground, panel, filled)
    # 区域里有头像（聊天、评论、会话列表）：只要「谁说了什么」，名字、内容缺一样就不成一条，
    # 不归任何人的（按钮、图标认成的「人」「V」「不」、撤回提示、时间）都不要。
    # 整块一个头像都没有（专门框了群公告）：照常按位置合段，单独一个字的段不要
    # 没有头像、一行写成「名字：内容」的（朋友圈评论区）也是谁说了什么
    for b in plain:
        m = COLON_SAID.match(b.text.strip()) if b.kind == "text" and "\n" not in b.text.strip() else None
        if m and stamp is not None and stamp(b.text):  # 「星期六20:56」是时间
            continue
        if m and re.search(r"[^\W\d_]", m.group(1)):  # 名字里至少有一个字母或汉字：「5:48 PM」是时间
            said_all.append(Block("text", m.group(2).strip(), b.x, b.y, b.w, b.h, m.group(1)))
    if said_all:
        return sorted(said_all + stamps, key=lambda b: (b.y, b.x))
    # 没有头像时只要字：只有图片、没有字的块（盖在聊天上的表情面板）既不知道是谁、也没有内容
    words = [b for b in plain if b.kind == "text" and len(b.text.strip()) > 1]
    return sorted(words + stamps, key=lambda b: (b.y, b.x)) if stamps else words


SAME_GROUND = 5  # 两行字的底色差不到这么多：同一块底（同一个气泡）。浅色的气泡和底板只差十来个色阶


def paragraphs(blocks: list[Block], ground: Callable[[Block], np.ndarray] | None = None,
               panel: np.ndarray | None = None, filled: Callable[[Block, Block], bool] | None = None) -> list[Block]:
    """一栏里按读的顺序合段：上下挨得近、左边对齐、底色一样（或者上面是底板上的人名、下面是气泡里他的消息）的字合成一段
    （换行连起来）；图片接在正上方底板上的人名后面，没有人名就自己一段，图片下面的字不接到图片后面。
    接到最近的、正好在它上面的那一段后面；都接不上就另起一段。
    ground：一行字的底色，panel：这一栏底板的颜色（不给就不看底色）；
    filled(上, 下)：两行之间是不是一直是下面那行的底色（同一个气泡）。"""
    def same(a: np.ndarray, b: np.ndarray) -> bool:
        return float(np.abs(a - b).max()) <= SAME_GROUND

    def reach(upper: Block, lower: Block) -> float:
        """这两行最多隔多远（几个字高）还算一段：一般 MERGE_GAP；底板上的人名、正下方是他的气泡：NAME_GAP；
        中间一直是同一个气泡的颜色（引用框和正文、长消息分了几块）：BUBBLE_GAP。"""
        if ground is None:
            return MERGE_GAP
        up, low = ground(upper), ground(lower)
        if panel is not None and same(up, panel) and not same(low, panel):
            return NAME_GAP
        if same(up, low) and (panel is None or not same(low, panel)) and filled is not None and filled(upper, lower):
            return BUBBLE_GAP
        return MERGE_GAP if same(up, low) else -1.0

    texts = [b.h for b in blocks if b.kind == "text"]
    lh = float(np.median(texts)) if texts else 20.0
    out: list[list[Block]] = []
    for b in blocks:
        host = None
        if b.kind == "text":
            for para in reversed(out):
                last = para[-1]
                gap = b.y - (last.y + last.h)
                if last.kind == "text" and -lh / 2 <= gap <= reach(last, b) * lh and (
                        abs(b.x - para[0].x) <= ALIGN * lh or min(b.x + b.w, last.x + last.w) - max(b.x, last.x) > 0):
                    host = para
                    break
                if gap > BUBBLE_GAP * lh:  # 更上面的只会更远
                    break
        elif out and ground is not None and panel is not None:  # 图片：正上方是只有一行的人名（在底板上），接在名字后面
            para = out[-1]
            last = para[-1]
            gap = b.y - (last.y + last.h)
            if (len(para) == 1 and last.kind == "text" and same(ground(last), panel) and -lh / 2 <= gap <= NAME_GAP * lh
                    and abs(b.x - last.x) <= ALIGN * lh):
                host = para
        if host is None:
            out.append([b])
        else:
            host.append(b)
    merged = []
    for para in out:
        first = para[0]
        if len(para) == 1:
            merged.append(first)
            continue
        x, y = min(p.x for p in para), first.y
        right, bottom = max(p.x + p.w for p in para), max(p.y + p.h for p in para)
        merged.append(Block("text", "\n".join(p.text for p in para), x, y, round(right - x, 1), round(bottom - y, 1)))
    return merged


def suggest_region(shot: np.ndarray, scale: float, read: Callable[[np.ndarray], list[TextBox]],
                   top: float = 0.0) -> tuple[float, float, float, float] | None:
    """默认框哪一块：最宽、又有字的那一栏（聊天区一般最宽：会话列表的名字加预览，字数反而比聊天还多），
    上下贴着这一栏里的字。top：标题栏这么高（点）以上不要。读不到字返回 None。"""
    w = shot.shape[1]
    y0 = int(top * scale)
    crop = shot[y0:, :]
    boxes = read(crop)
    if not boxes:
        return None
    edges = [0, *separators(crop, scale), w]
    cols = [(b - a, a, b, [t for t in boxes if a <= t.x + t.w / 2 < b]) for a, b in itertools.pairwise(edges)]
    _, a, b, inside = max((c for c in cols if c[3]), key=lambda c: c[0])
    pad = 6 * scale
    ty = max(0.0, min(t.y for t in inside) - pad)
    by = min(float(crop.shape[0]), max(t.y + t.h for t in inside) + pad)
    return (round(a / scale, 1), round((y0 + ty) / scale, 1), round((b - a) / scale, 1), round((by - ty) / scale, 1))


def reading_order(blocks: list[Block]) -> list[Block]:
    """从上到下、同一行从左到右。先分行（中线差不到半个字高算同一行），再在行里按 x 排：
    聊天里左右两边的气泡、居中的时间差不多一样高，直接按 y 排会因为一两个像素前后颠倒，下次就对不齐了。"""
    if not blocks:
        return []
    texts = [b.h for b in blocks if b.kind == "text"]
    half = (float(np.median(texts)) if texts else 20.0) / 2
    rows: list[list[Block]] = []
    for b in sorted(blocks, key=lambda b: b.y + b.h / 2):
        mid = b.y + b.h / 2
        if rows and mid - (rows[-1][0].y + rows[-1][0].h / 2) <= half:
            rows[-1].append(b)
        else:
            rows.append([b])
    return [b for row in rows for b in sorted(row, key=lambda b: b.x)]
