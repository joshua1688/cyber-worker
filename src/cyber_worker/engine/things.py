"""游戏里的实体知识库（entity knowledge base）：每类画面上的东西是什么角色（object role / affordance label）。

用途：分层智能体（hierarchical agent）里，底层控制器（low-level controller，带前瞻搜索和安全护盾
safety shield 的反应式策略 reactive policy）靠这张表决定怎么对待每类东西；
高层规划器（high-level planner，本地模型）只在开局识别规则、或者底层卡住上报（escalation）时介入。

存在 state.db 的 records 表（种类 thing，一个程序一条），记忆窗口「学会的本事 › 画面上的东西」里能看、能改。
标注来源（label provenance）有固定的优先级，写死在这里——人工覆盖（human-in-the-loop override）最高：
  user（人工标注）> seen（亲身观测 / 交互得出）> model（模型先验猜测）。
  - 人工改过类别的：观测再怎么来都不改，只累加交互次数；观测和人工标注冲突（label conflict）记在 against 里，
    多了在说明里写出来，由人决定改不改。
  - 观测过的：模型再怎么说都不改。
一条 = 一个类（class）；looks 是这个类的各种外观（sprite variant），每种一张自动截取的缩略图、交互次数；
某个外观行为特殊时可以拆成单独的类（split）。
"""

from __future__ import annotations

import datetime
import itertools
import threading

from cyber_worker.engine.ports.memory import RecordStore

# 给人看、人能改的五个角色（role），每个一句默认说明（记忆窗口的选项和灰字）
KINDS = {
    "奖励": "去拿、去吃",
    "障碍": "绕开，过不去",
    "危险": "碰了会死，不动的",
    "敌人": "会动、会来伤我",
    "没用的": "不用管，可以穿过",
}
# 底层控制器怎么对待：good 去拿；wall 不可通行、可贴着走；bad 别碰；enemy 别碰、还要躲远；none 可通行、忽略
ROLE = {"奖励": "good", "障碍": "wall", "危险": "bad", "敌人": "enemy", "没用的": "none"}
# 底层控制器 / 高层规划器用的细类型（fine-grained type）→ 五个角色
DETAIL = {
    "奖励": "奖励", "道具": "奖励", "补给": "奖励", "钥匙": "奖励", "出口": "奖励",
    "敌人": "敌人", "子弹": "敌人",
    "陷阱": "危险", "预警区": "危险", "边界": "危险", "危险": "危险",
    "障碍": "障碍", "门": "障碍", "可推动的": "障碍", "可破坏的": "障碍", "墙": "障碍",
    "平台": "没用的", "传送门": "没用的", "花色": "没用的", "友方": "没用的", "空地": "没用的", "没用的": "没用的",
}
# 伤害程度（harm severity）：躲的时候程度高的优先；程度低又没确认过的可以去试，试了没事就是认错了
HARMS = ("一碰就死", "掉血", "挡路", "没事")
DEFAULT_HARM = {"危险": "一碰就死", "敌人": "一碰就死", "障碍": "挡路", "奖励": "没事", "没用的": "没事"}
RANK = {"model": 0, "seen": 1, "user": 2}  # 标注来源的优先级（provenance precedence）
AGAINST_SHOW = 3   # 碰的结果和你说的对不上这么多回，才在说明里写出来
MAX_LOOKS = 40     # 一家最多留几种样子


def kind_of(word: str | None) -> str | None:
    """任何说法 → 五类之一；认不出就 None。"""
    if not word:
        return None
    return word if word in KINDS else DETAIL.get(word)


def how(item: dict) -> str:
    """灰字：角色的默认说明，后面接上和角色一致的观测结果；人工标注和观测冲突时也写出来。"""
    kind = item.get("kind", "没用的")
    parts = [KINDS.get(kind, "")]
    n, score, deaths = item.get("touched", 0), item.get("score", 0), item.get("deaths", 0)
    if kind == "奖励" and score > 0 and n:
        avg = score / n
        parts.append(f"一个 +{avg:.0f} 分" if abs(avg - round(avg)) < 0.05 else f"一个约 +{avg:.1f} 分")
    if kind in ("危险", "敌人", "障碍") and deaths and n and deaths >= n * 0.5:
        parts.append("碰到就输")
    text = "，".join(p for p in parts if p)
    if item.get("by") == "user" and item.get("against", 0) >= AGAINST_SHOW:
        text += f"（和你说的不一样：{item.get('against_why') or '碰的结果对不上'}）"
    return text


def harm_of(item: dict) -> str:
    """这种东西的伤害程度：记过就用记的，没记就按类别的默认。"""
    h = item.get("harm")
    if item.get("by") == "user" and item.get("harm_by") != "user":
        h = None                          # 你改了类别、没单独改伤害：伤害跟着你定的类别走
    return h if h in HARMS else DEFAULT_HARM.get(item.get("kind"), "一碰就死")


def _today() -> str:
    return datetime.date.today().isoformat()


class ThingBook:
    """一个程序一张表。线程安全：底层控制器在后台写，记忆窗口同时在改。"""

    def __init__(self, store: RecordStore) -> None:
        self.store = store
        self._lock = threading.Lock()

    # ---------- 读 ----------
    def items(self, program: str) -> list[dict]:
        return self.store.load(program)

    def programs(self) -> list[str]:
        return [p for p in self.store.names() if self.store.load(p)]

    def find(self, program: str, sig: str) -> dict | None:
        return next((x for x in self.items(program) if any(lk.get("sig") == sig for lk in x.get("looks", ()))), None)

    def roles(self, program: str) -> dict[str, dict]:
        """给底层控制器用：每种外观（sig）→ 角色、怎么对待、标注来源。"""
        out = {}
        for x in self.items(program):
            for lk in x.get("looks", ()):
                out[lk["sig"]] = {"kind": x["kind"], "role": ROLE.get(x["kind"], "none"), "by": x.get("by", "model"),
                                  "name": x.get("name", ""), "detail": x.get("detail", ""), "id": x["id"],
                                  "verb": x.get("verb", ""), "harm": harm_of(x), "harm_by": x.get("harm_by"),
                                  "memo": lk.get("memo") or {}, "pic": bool(lk.get("pic"))}
        return out

    # ---------- 底层控制器（观测）/ 高层规划器（模型先验）写 ----------
    def learn(self, program: str, sig: str, *, by: str, kind: str | None = None, name: str = "", pic: str = "",
              touched: int = 0, score: float = 0, deaths: int = 0, family: str | None = None,
              memo: dict | None = None, harm: str | None = None, verb: str = "") -> dict:
        """记一种东西。verb：碰到它时怎么说（吃到 / 掉进……），直播字幕用，界面不显示。
        by：seen（交互观测）/ model（模型先验）。按来源优先级决定改不改角色；交互次数总是累加。
        harm：伤害程度（HARMS 之一），和角色同一套来源优先级。
        family：同一家的另一种样子的 sig，有就并进那一家。memo：底层控制器自己的统计，原样存在这种外观上，界面不显示。"""
        if by not in ("seen", "model"):
            raise ValueError("自动写入只能是 seen / model，人工标注走 set_kind")
        k = kind_of(kind)
        if k == "障碍" and harm == "一碰就死":
            k, kind = "危险", "陷阱"           # 障碍只挡路、能贴着走；碰了就死的是危险（不动的 = 陷阱）
        with self._lock:
            items = self.items(program)
            item = next((x for x in items if any(lk.get("sig") == sig for lk in x.get("looks", ()))), None)
            if item is None and family:
                item = next((x for x in items if any(lk.get("sig") == family for lk in x.get("looks", ()))), None)
                if item is not None and len(item["looks"]) < MAX_LOOKS:
                    item["looks"].append({"sig": sig, "pic": pic, "n": 0})
            if item is None:
                if k is None:
                    return {}
                item = {"id": _next_id(items), "name": name, "kind": k, "detail": kind if kind != k else "", "by": by,
                        "touched": 0, "score": 0, "deaths": 0, "against": 0, "looks": [{"sig": sig, "pic": pic, "n": 0}],
                        "created": _today(), "last_seen": _today()}
                items.append(item)
            elif k is not None:
                if RANK[by] >= RANK[item.get("by", "model")]:
                    if item.get("by") != "user":
                        item["kind"], item["detail"], item["by"] = k, (kind if kind != k else ""), by
                elif item.get("by") == "user" and by == "seen" and ROLE[k] != ROLE[item["kind"]]:
                    item["against"] = item.get("against", 0) + max(1, touched)
                    item["against_why"] = _why(k, item.get("against", 0))
            if harm in HARMS and item.get("harm_by") != "user" and RANK[by] >= RANK.get(item.get("harm_by", "model"), 0):
                item["harm"], item["harm_by"] = harm, by
            outranks = RANK[by] >= RANK.get(item.get("name_from", "model"), 0)
            if name and not item.get("name_by_user") and (not item.get("name") or outranks):
                item["name"], item["name_from"] = name, by
            if verb:
                item["verb"] = verb
            look = next(lk for lk in item["looks"] if lk["sig"] == sig)
            if pic and not look.get("pic"):
                look["pic"] = pic
            look["n"] = look.get("n", 0) + touched
            if memo is not None:
                look["memo"] = memo
            item["touched"] = item.get("touched", 0) + touched
            item["score"] = item.get("score", 0) + score
            item["deaths"] = item.get("deaths", 0) + deaths
            if touched:
                item["last_seen"] = _today()
            self.store.save(items, program)
            return dict(item)

    # ---------- 人工标注（记忆窗口里改）----------
    def set_kind(self, program: str, thing_id: str, kind: str) -> dict:
        if kind not in KINDS:
            raise ValueError("没有这一类")
        return self._edit(program, thing_id, lambda x: x.update(kind=kind, detail="", by="user", against=0, against_why="",
                                                               harm=DEFAULT_HARM[kind], harm_by="user"))

    def set_harm(self, program: str, thing_id: str, harm: str) -> dict:
        if harm not in HARMS:
            raise ValueError("没有这一档")
        return self._edit(program, thing_id, lambda x: x.update(harm=harm, harm_by="user"))

    def rename(self, program: str, thing_id: str, name: str) -> dict:
        name = name.strip()[:40]
        if not name:
            raise ValueError("写个名字再保存")
        return self._edit(program, thing_id, lambda x: x.update(name=name, name_by_user=True))

    def forget_all(self, program: str) -> int:
        """这个程序画面上的东西全部不要了（记忆弹窗「删除」）。返回删掉几样；旧的留在修改历史里。"""
        with self._lock:
            n = len(self.store.load(program))
            self.store.delete(program)
            return n

    def delete(self, program: str, thing_id: str) -> None:
        with self._lock:
            items = self.items(program)
            if not any(x["id"] == thing_id for x in items):
                raise KeyError(thing_id)
            self.store.save([x for x in items if x["id"] != thing_id], program)

    def split(self, program: str, thing_id: str, sig: str) -> dict:
        """把一个类里的某种外观拆成单独的类：先沿用原来的角色，人再改。"""
        with self._lock:
            items = self.items(program)
            item = next((x for x in items if x["id"] == thing_id), None)
            if item is None:
                raise KeyError(thing_id)
            look = next((lk for lk in item["looks"] if lk["sig"] == sig), None)
            if look is None or len(item["looks"]) < 2:
                raise ValueError("只有这一种样子，用不着拿出来")
            item["looks"].remove(look)
            share = look.get("n", 0) / max(1, item.get("touched", 0) or 1)
            new = {"id": _next_id(items), "name": item.get("name", ""), "kind": item["kind"], "detail": item.get("detail", ""),
                   "by": item.get("by", "model"), "touched": look.get("n", 0),
                   "score": round(item.get("score", 0) * share, 2), "deaths": round(item.get("deaths", 0) * share),
                   "against": 0, "looks": [look], "created": _today(), "last_seen": item.get("last_seen", _today())}
            item["touched"] = max(0, item.get("touched", 0) - new["touched"])
            items.insert(items.index(item) + 1, new)
            self.store.save(items, program)
            return dict(new)

    def _edit(self, program: str, thing_id: str, change) -> dict:
        with self._lock:
            items = self.items(program)
            item = next((x for x in items if x["id"] == thing_id), None)
            if item is None:
                raise KeyError(thing_id)
            change(item)
            self.store.save(items, program)
            return dict(item)


def _why(seen_kind: str, n: int) -> str:
    if ROLE[seen_kind] in ("bad", "enemy", "wall"):
        return f"碰了 {n} 回都输了"
    if ROLE[seen_kind] == "good":
        return f"碰了 {n} 回都加了分"
    return f"碰了 {n} 回都没事"


def _next_id(items: list[dict]) -> str:
    used = {x.get("id") for x in items}
    return next(f"t{i}" for i in itertools.count(1) if f"t{i}" not in used)
