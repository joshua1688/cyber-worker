---
name: puzzle
description: 益智解谜：扫雷、数独、推箱子、2048、三消、拼图这类一步一步想清楚再动的
allowed-tools: grid route calc
metadata:
  title: 益智解谜
  extends: games
  keywords:
  - 扫雷
  - 数独
  - 推箱子
  - 2048
  - 合成
  - 三消
  - 消消乐
  - 拼图
  - 华容道
  - 解谜
  - 益智
  dimensions:
    实时性: 回合制，可以慢慢想
---
## 怎么玩
- 不着急：每一步之前看清整个局面，能推出来的先推出来（推不出来才试）。
- 画面上有格子地图（第几行、墙）时：用 grid 看清位置，用 route 走过去，不要自己数格子；要算的用 calc。
- 一次能确定好几步就用 steps 连着做。
