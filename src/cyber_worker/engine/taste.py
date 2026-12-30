"""内容偏好（用户画像）：人格页的兴趣、不看、边界、不理的人，浏览和推荐时用（content-based filtering）。

先过滤（不看、边界、不理的人），再排序（兴趣在前），留一点没设过的（exploration）。
只管用户没点名内容的时候；点名了看什么，当次的话优先。每个平台同一套，不分应用写。
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

EXPLORE_EVERY = 5  # 挑给用户的内容里，大约每几条留一条兴趣以外的


@dataclass(frozen=True)
class Taste:
    likes: tuple[str, ...] = ()
    skips: tuple[str, ...] = ()
    topics: tuple[str, ...] = ()  # 边界：不想碰的话题
    people: tuple[str, ...] = ()  # 不理的人

    def __bool__(self) -> bool:
        return bool(self.likes or self.skips or self.topics or self.people)


NO_TASTE = Taste()  # 什么都没设


def from_persona(p: Mapping[str, Any]) -> Taste:
    """存着的人格 → 内容偏好。"""
    def words(key: str) -> tuple[str, ...]:
        got = p.get(key)
        return tuple(dict.fromkeys(w for x in got if (w := " ".join(str(x).split())))) if isinstance(got, list) else ()
    return Taste(words("likes"), words("skips"), words("noTopics"), words("noPeople"))


def lines(t: Taste) -> list[str]:
    """设了什么，一类一行；没设的不写。"""
    rows = (("爱看", t.likes), ("不看", t.skips), ("边界（不想碰的话题，看内容时也避开）", t.topics),
            ("不理的人", t.people))
    return [f"- {name}：{'、'.join(got)}" for name, got in rows if got]


BROWSE = f"""刷视频、逛朋友圈和动态、看论坛帖子、看新闻、替用户挑东西、盯着有没有新内容时用它，哪个平台都一样。
先分清用户这次要的是哪种：
- **让你挑**（随便刷刷、逛逛、看看有什么有意思的、推荐几个、从一堆里挑几条最火的或最重要的、
  到点去看看有没有新的）：照下面的偏好来。说了按什么排（最火、最新），就从高到低数，沾了不看的跳过、往后补，补够他要的数。
- **说定了要看什么**（某个帖子、某个人、某个话题，搜某样东西，
  要全部、要逐条、要排在前面的几条不许挑，「大家都发了什么」「每个讲什么」）：照他说的做，一条不跳、一条不瞒，哪怕正好是他不看的或边界里的；他这次说的话比设置优先。

让你挑的时候，每看到一条先按意思归类（不是看有没有出现那几个词：讲显卡的算科技，科技号发的带货算广告）：
- 沾了不看、边界、不理的人：马上划走，不点开、不看评论、不推荐。同时也沾爱看的，照样算不看。
- 爱看的：多看一会儿，值得的再点开正文或评论；列表里先点这种。
- 都不沾、拿不准的：看一眼就过，不当成不看的。
- 挑给用户的里面大约每 {EXPLORE_EVERY} 条留 1 条爱看以外的新鲜东西，不全是同一种。
- 他限定了范围就在范围里按偏好挑，不把爱好硬塞进去（要国产剧就推国产剧，不变成科技片）。
- 说了要刷几个，划走的也算在数里。
- 交差时说挑了哪几条、每条为什么合他口味；跳过的只说一句几条、哪几类（「跳过 3 条：
  晒娃、带货、你不理的人」），不写是谁发的、发了什么：他就是不想看到。
- 不为了让平台推得更准去点赞、关注、收藏、点「不感兴趣」：那会改他的账号。"""

REACH = """你主动开口时：边界里的话题、不理的人一个字都不提，不看的也不拿来当话题；想找轻松的话头，从爱看的里找。"""

# 交差核对时多问的一样（engine/final_check）
PICKED = "让助手挑"
CHECK = """这次多核对一样，JSON 里多两栏 "mode" 和 "unwanted"，先答 mode。
mode 只看用户的话，三选一：
- "让助手挑"：看什么由助手定（随便看看、推荐、从一堆里挑几条、有没有新的）。
- "要全部"：每个都要说、逐条、大家都发了什么、整理一份清单；照顺序要前几个（「前 5 条分别讲什么」）也算，那是排好的，不用挑。
- "点名"：说了要看哪个话题、哪个人、哪一类、哪一个。
unwanted：回答里挑给用户的东西，有没有沾上他不要的。mode 不是"让助手挑"就给空列表。他不要的：{avoid}。
- 按意思归类，明摆着是才算，拿不准的不算；「跳过几条、哪几类」这种交代不算。
- 每处一个 {{"quote": "抄回答里那一条的几个字", "kind": "沾了哪一样，照抄上面的词"}}。"""

CHAT = """推荐东西时照这个来：避开不看的和边界里的，爱看的优先，但他限定了范围就在范围里挑，不硬塞爱好。
边界里的话题你别主动提起；他自己说起、点名要的，照常聊、照常做。"""


def avoided(t: Taste) -> tuple[str, ...]:
    """不想看到的都在这：不看的、边界里的、不理的人。"""
    return tuple(dict.fromkeys((*t.skips, *t.topics, *t.people)))


def block(t: Taste, rules: str = BROWSE) -> str:
    """给模型看的一段；什么都没设就是空的。"""
    return "## 用户爱看什么、不看什么（用户在人格页设的）\n" + "\n".join(lines(t)) + "\n\n" + rules if t else ""
