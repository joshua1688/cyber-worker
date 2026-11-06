---
name: snake
description: 贪吃蛇：用方向键让蛇吃果子，撞墙或撞到自己就输
metadata:
  title: 贪吃蛇
  extends: action-arcade
  aliases:
  - 贪吃蛇
  - Snake
---
## 规则
- 不能往相反方向走。
- 身体会跟过来，绕回去时别撞到自己（route 的 avoid 里写上身体）。
