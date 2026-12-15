"""连珠类棋（m,n,k-game）：m 行 n 列的棋盘，两人轮流落子，先连成 k 个的赢。井字棋 = 3,3,3，五子棋 = 15,15,5。

信息全公开（determinize 原样返回），实现回合制统一接口（api.State），和牌类共用同一个搜索。
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .api import TERMINAL

EMPTY = -1
DIRS = ((0, 1), (1, 0), (1, 1), (1, -1))
NEAR = 2  # 大棋盘上只考虑离已有棋子这么近的空格（开局下中间）


@dataclass(frozen=True)
class MnkState:
    rows: int
    cols: int
    k: int
    board: tuple[int, ...]  # 每格谁的子，EMPTY 没有
    turn: int = 0
    winner: int | None = None  # 连成了的那一方
    players: int = 2

    @classmethod
    def new(cls, rows: int, cols: int, k: int) -> MnkState:
        return cls(rows, cols, k, (EMPTY,) * (rows * cols))

    def current_player(self) -> int:
        return TERMINAL if self.is_terminal() else self.turn

    def is_terminal(self) -> bool:
        return self.winner is not None or EMPTY not in self.board

    def returns(self) -> Sequence[float]:
        if self.winner is None:
            return [0.5, 0.5]
        return [1.0 if p == self.winner else 0.0 for p in range(2)]

    def legal_actions(self) -> list[int]:
        empty = [i for i, v in enumerate(self.board) if v == EMPTY]
        if self.rows * self.cols <= 25 or len(empty) == len(self.board):
            return empty if len(empty) < len(self.board) else [self._centre()]
        return [i for i in empty if self._near(i)]

    def child(self, action: int) -> MnkState:
        board = list(self.board)
        board[action] = self.turn
        won = self.turn if self._line(board, action) else None
        return replace(self, board=tuple(board), turn=1 - self.turn, winner=won)

    def determinize(self, rng: random.Random) -> MnkState:
        return self

    def rollout_action(self, rng: random.Random) -> int:
        moves = self.legal_actions()
        for who in (self.turn, 1 - self.turn):  # 能赢先赢，对方要赢先堵
            for m in moves:
                board = list(self.board)
                board[m] = who
                if self._line(board, m):
                    return m
        return rng.choice(moves)

    # ---------- 内部 ----------

    def _centre(self) -> int:
        return (self.rows // 2) * self.cols + self.cols // 2

    def _near(self, i: int) -> bool:
        r, c = divmod(i, self.cols)
        for dr in range(-NEAR, NEAR + 1):
            for dc in range(-NEAR, NEAR + 1):
                rr, cc = r + dr, c + dc
                if 0 <= rr < self.rows and 0 <= cc < self.cols and self.board[rr * self.cols + cc] != EMPTY:
                    return True
        return False

    def _line(self, board: list[int], i: int) -> bool:
        who = board[i]
        r, c = divmod(i, self.cols)
        for dr, dc in DIRS:
            n = 1
            for sign in (1, -1):
                rr, cc = r + sign * dr, c + sign * dc
                while 0 <= rr < self.rows and 0 <= cc < self.cols and board[rr * self.cols + cc] == who:
                    n += 1
                    rr, cc = rr + sign * dr, cc + sign * dc
            if n >= self.k:
                return True
        return False
