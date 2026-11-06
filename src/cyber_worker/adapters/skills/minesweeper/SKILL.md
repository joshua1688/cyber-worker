---
name: minesweeper
description: 扫雷：点开格子，数字是周围的雷数，点开所有没有雷的格子就赢
metadata:
  title: 扫雷
  extends: puzzle
  aliases:
  - 扫雷
  - Minesweeper
---
## 规则
- 一个数字只管它周围那 8 格。=0 只说明这 8 格没雷，更远的格子不知道。
- 一个数字周围没开的格子数正好等于这个数字，这几格才都是雷；已经找全了雷的数字，它周围剩下的没开的格子都安全。
- 推不出来的就挑一个试。
