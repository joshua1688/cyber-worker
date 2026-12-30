"""待审队列（human-in-the-loop 审批）：模型自己写的、要发出去的内容先放这里，用户点头才发。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# 状态：pending 待审 → approved 通过（等着发）/ rejected 不发 → sending 正在发 → sent 已发 / failed 没发成；
# held = 代聊「先不回」想好的开头：先不给用户看，到点（meta.show_at）对方还没来找才变成待审
STATUSES = ("held", "pending", "approved", "rejected", "sending", "sent", "failed")


@dataclass
class ReviewItem:
    id: int
    created_at: str
    source: str  # assistant：助手拟的；automation：自动化（监控、发帖）拟的
    app: str  # 发到哪个应用（程序名）
    to: str  # 发给谁：联系人、群名或帖子
    draft: str  # 模型拟的内容
    said: str = ""  # 在回复什么（原话）
    why: str = ""  # 为什么要回
    workflow: str = ""  # 用哪个工作流发，没有就让助手自己去发
    status: str = "pending"
    final: str = ""  # 用户确认的内容（可能改过）
    reason: str = ""  # 不发的理由：不该回 / 不像我 / 跳过
    result: str = ""  # 发送结果说明
    decided_at: str = ""
    run_id: str = ""  # 去发的那次助手任务
    meta: str = ""  # 代聊的判断（JSON：阶段、对方的信号、这一步打算干什么、先不回、等几分钟再发）
    send_after: str = ""  # 用户点了确认后最早什么时候发（不秒回）；空 = 马上

    @property
    def edited(self) -> bool:
        return bool(self.final) and self.final.strip() != self.draft.strip()


class ReviewQueue(Protocol):
    def add(self, item: ReviewItem) -> int: ...
    def get(self, item_id: int) -> ReviewItem | None: ...
    def items(self, statuses: tuple[str, ...] = (), limit: int = 200) -> list[ReviewItem]: ...
    def update(self, item_id: int, **fields) -> None: ...
