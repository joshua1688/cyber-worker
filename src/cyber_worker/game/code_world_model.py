"""代码世界模型（code world model）：模型把游戏规则写成一段能运行的代码，拿经历逐条核对，推不对的交回去改。

世界模型 = 一段程序 step(状态, 动作) → (下一个状态, 得分, 结束没有)，用经验回放（replay buffer）验证和修。
每一类玩法的状态格式、动作、可用零件、提示词和「怎么算推对」在 world_model_specs/ 里，这里只管通用的工作流：
写 → 核对 → 把推错的交回去修 → 留准确率最高的那版。

  python -m cyber_worker.game.code_world_model 练习泡泡下落              # 下落摆放类（默认）
  python -m cyber_worker.game.code_world_model 练习实时贪吃蛇 grid_move   # 走格子类
"""
import json
import re
import signal
import sys

from . import env
from .paths import KNOW
from .world_model_specs import falling, grid_move

SPECS = {falling.NAME: falling, grid_move.NAME: grid_move}
ROUNDS = 4            # 最多改几轮
SHOW = 3              # 每轮给模型看几条推错的
TIME_LIMIT = 5        # 一段代码把全部经历推一遍最多几秒（写出死循环就算错）
SAFE_BUILTINS = ("range", "len", "min", "max", "abs", "sum", "any", "all", "enumerate", "zip", "list", "tuple", "set",
                 "dict", "sorted", "int", "float", "bool", "reversed", "isinstance", "ValueError", "IndexError",
                 "KeyError", "Exception")


def spec_of(genre):
    return SPECS[genre or falling.NAME]


def load_transitions(app, genre=None):
    return spec_of(genre).transitions(app)


class _Slow(Exception):
    pass


def compile_step(code, genre=None):
    """把代码编译成 step 函数：只能用规格给的零件和少数内建函数（沙箱）。"""
    ns = dict(spec_of(genre).PARTS)
    b = __builtins__
    ns["__builtins__"] = {k: b[k] if isinstance(b, dict) else getattr(b, k) for k in SAFE_BUILTINS}
    exec(code, ns)
    return ns["step"]


def check(code, trans, genre=None):
    """一步预测准确率 + 推错的那几条（经历, 推出来的或出错信息）。"""
    spec = spec_of(genre)
    try:
        step = compile_step(code, genre)
    except Exception as e:
        return 0.0, [("compile", f"代码运行不了：{e}")]
    fails, ok = [], 0

    def alarm(*_):
        raise _Slow()
    signal.signal(signal.SIGALRM, alarm)
    signal.alarm(TIME_LIMIT)
    try:
        for t in trans:
            right, got = spec.predict(step, t)
            if right:
                ok += 1
            else:
                fails.append((t, got))
    except _Slow:
        return 0.0, [("slow", f"推一遍超过 {TIME_LIMIT} 秒，可能死循环")]
    finally:
        signal.alarm(0)
    return ok / max(1, len(trans)), fails


def ask_code(prompt, think=False):
    """写代码不想（快）；修代码先想清楚（推错的原因常常藏得深）。"""
    body = {"model": env.MODEL, "temperature": 0.2, "max_tokens": 12000 if think else 4000,
            "chat_template_kwargs": {"enable_thinking": think}, "messages": [{"role": "user", "content": prompt}]}
    out = env.post(env.URL, body, timeout=900 if think else 240)["choices"][0]["message"]["content"]
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S)
    m = re.search(r"```(?:python)?\n(.*?)(?:```|$)", out, re.S)   # 没收尾的代码块也取
    code = (m.group(1) if m else out).strip()
    return "\n".join(line for line in code.splitlines() if not line.strip().startswith("#"))


def _ask_step(prompt, think, log):
    """要一段带 step 的代码。思考把篇幅用光了、回来的不是代码：不思考再要一次，不白白浪费一轮。"""
    code = ask_code(prompt, think=think)
    if "def step" not in code and think:
        log("回来的不是代码（多半是想太久把篇幅用光了），不思考再要一次")
        code = ask_code(prompt, think=False)
    return code


def _fail_text(spec, fails, trans=()):
    """推错的几条；规格能挑对比示例（contrastive examples）就再配上推对了的相近几条：两边一比，差别就是漏掉的规则。"""
    if fails and fails[0][0] in ("compile", "slow"):
        return fails[0][1]
    text = spec.fail_text(fails[:SHOW])
    if hasattr(spec, "contrast"):
        wrong = [t for t, _ in fails]
        right = [t for t in trans if t not in wrong]
        text += spec.contrast(wrong[:SHOW], right)
    return text


def learn(app, genre=None, log=print, know=None):
    """学 / 修这个游戏的代码世界模型。返回（代码, 一步预测准确率）。存在 spec.code_path(app)。"""
    spec = spec_of(genre)
    trans = spec.transitions(app)
    if not trans:
        log("还没有经历，世界模型等下一局再学")
        return None, 0.0
    if know is None:            # 画面上的说明文字、开局的判断：玩的时候存下的（各玩法一份），没有就用这个游戏的知识文件
        for f in (KNOW / f"{app}.{spec.NAME}.context.json", KNOW / f"{app}.json"):
            if f.exists():
                know = json.loads(f.read_text())
                break
        know = know or {}
    saved = spec.code_path(app)
    best_code, best_acc = None, -1.0
    if saved.exists():
        best_code = saved.read_text()
        best_acc, _ = check(best_code, trans, spec.NAME)
        log(f"已有的世界模型：一步预测准确率 {best_acc:.0%}（{len(trans)} 条经历）")
    if best_acc < 1.0:
        code = best_code or _ask_step(spec.write_prompt(trans, know), False, log)
        for r in range(ROUNDS + 1):
            acc, fails = check(code, trans, spec.NAME)
            why = f"：{fails[0][1]}" if fails and fails[0][0] in ("compile", "slow") else ""
            log(f"第 {r} 版：一步预测准确率 {acc:.0%}（{len(trans)} 条）{why}")
            if acc > best_acc:
                best_code, best_acc = code, acc
            if acc >= 1.0 or r == ROUNDS:
                break
            code = _ask_step(spec.repair_prompt(code, len(trans), round(acc * len(trans)), _fail_text(spec, fails, trans)),
                             True, log)
    saved.write_text(best_code)
    log(f"世界模型存好：{saved.name}，一步预测准确率 {best_acc:.0%}")
    return best_code, best_acc


if __name__ == "__main__":
    learn(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
