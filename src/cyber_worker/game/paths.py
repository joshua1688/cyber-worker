"""游戏智能体用到的位置和模型设置。

智能体在子进程里跑（`python -m cyber_worker.game.play`），这些都由父进程（工作室）通过环境变量传进来：
- CW_GAME_DIR：学到的东西（每个游戏的规律、经历、世界模型代码）和调试输出放哪，默认 user_data/game
- CW_STATE_DB：工作室的 state.db（「画面上的东西」表，记忆弹窗里能看能改）
- CW_LLM_PROVIDER / CW_LLM_URL / CW_LLM_MODEL / CW_LLM_KEY：设置 › 模型服务 里配的那一个（订阅时没有地址）
"""

from __future__ import annotations

import os
from pathlib import Path

MODELS = Path(__file__).parent / "models"  # 随项目发的小网络（价值网络、策略网络）
DATA = Path(os.environ.get("CW_GAME_DIR") or "user_data/game")
KNOW = DATA / "knowledge"  # 每个游戏学到的：规律、经历、世界模型
TMP = DATA / "tmp"  # 调试输出：死掉那一局的轨迹、学世界模型的日志
TRAIN = DATA / "train"  # 重新训练小网络时的数据（平时用不到）
STATE_DB = os.environ.get("CW_STATE_DB") or "user_data/state.db"

LLM_URL = (os.environ.get("CW_LLM_URL") or "").rstrip("/") + "/chat/completions"
LLM_MODEL = os.environ.get("CW_LLM_MODEL") or ""
LLM_KEY = os.environ.get("CW_LLM_KEY") or ""
LLM_PROVIDER = os.environ.get("CW_LLM_PROVIDER") or ""

for _d in (KNOW, TMP):
    _d.mkdir(parents=True, exist_ok=True)
