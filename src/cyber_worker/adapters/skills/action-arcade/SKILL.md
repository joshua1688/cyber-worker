---
name: action-arcade
description: 动作街机：贪吃蛇、跑酷、射击、跳跃这类要手快的
allowed-tools: route play_game
metadata:
  title: 动作街机
  extends: games
  keywords:
  - 贪吃蛇
  - 跑酷
  - 射击游戏
  - 打砖块
  - 街机
  - 飞机大战
  dimensions:
    实时性: 实时
---
## 怎么玩
- 少想：画面一直在变，想久了时机就过了。看清下一个目标就按，按到下一个目标为止。
- 先跟用户说「我可以慢慢尝试，操作可能会有点慢，请你等一等」，再接着试。
- 有格子地图的用 route 一口气走过去，避开会撞上的东西。
- 要玩几局，就让 `play_game` 玩几局：局数只按它报回来的算。打开游戏、按重来键、回放已有的工作流都只是准备，不算玩了一局。
