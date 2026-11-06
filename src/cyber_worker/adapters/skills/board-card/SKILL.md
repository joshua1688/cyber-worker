---
name: board-card
description: 棋牌桌游：象棋、五子棋、围棋、斗地主、麻将这类和对手轮流来的
allowed-tools: grid
metadata:
  title: 棋牌桌游
  extends: games
  keywords:
  - 象棋
  - 五子棋
  - 围棋
  - 井字棋
  - 国际象棋
  - 斗地主
  - 麻将
  - 扑克
  - 桥牌
  - 棋牌
  dimensions:
    实时性: 轮流，等对方
    对象: 对人
---
## 怎么玩
- 每一步先看清对方刚才下在哪、出了什么，再决定自己的。
- 对方快要赢了先挡住，再想自己怎么赢。
- 棋盘是格子的用 grid 看位置。
- 赌钱、扣分的对局先问用户。
