---
name: adventure
description: 冒险探索：迷宫、第一人称、开放世界这类要自己找路的
allowed-tools: walk grid route
metadata:
  title: 冒险探索
  extends: games
  keywords:
  - 迷宫
  - 第一人称
  - 地牢
  - 冒险
  - 开放世界
  dimensions:
    画面: 只看得到一部分
---
## 怎么玩
- 看不到全图、只看得到眼前的：只做大决定（往哪条路走、回头），用 walk 连着走，到岔路它会停下来。
- 程序替你记地图（画面说明里「自己的地图」）：死路不再进；一条路走到头没东西，就用 walk 的 to + dir 回到「还没走过的路」那一格再往那边走；去看到过的东西（钥匙、门）跟前用 to 写它的名字。
- 看得到全图的（格子地图）用 grid、route。
- 要先拿到东西才能过的（钥匙开门）：先找东西；路上看到门先记下位置，拿到东西再回去。
