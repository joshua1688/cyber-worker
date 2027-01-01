"""读取 config.toml。目前只覆盖最小闭环用到的段落，其余段落按路线图逐步补上。"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class ExecutorConfig(BaseModel):
    pause_on_user_input: bool = True
    resume_after_idle_sec: float = 120
    # Windows 上 cmd 是 Win 键，带 Win 的组合常被系统占用，换一组
    panic_hotkey: str = "ctrl+alt+cmd+." if sys.platform == "darwin" else "ctrl+alt+shift+."
    dry_run: bool = False
    show_effects: bool = True  # 执行时在屏幕上画出点击、双击、拖动、滚动、按键等操作（目前只有 Windows）
    play_sounds: bool = True  # 执行时给操作配上音效：鼠标点击声、青轴打字声、回车（目前只有 Windows）


CLOCK = r"^([01]\d|2[0-3]):[0-5]\d$"  # HH:MM


class StudioConfig(BaseModel):
    # 全局快捷键：开始 / 停止录制（同一个键切换）。在任何窗口里都能按，按键本身不会被录进工作流
    record_hotkey: str = "alt+r"
    # 全局快捷键：空跑当前工作流（跳过「发送」，误按也不会发出去）。真正执行没有全局快捷键，只能在 studio 里确认
    dry_run_hotkey: str = "alt+t"
    theme: Literal["dark", "light", "system"] = "dark"
    record_delays: bool = True  # 录制时把操作之间的间隔录成延迟行
    record_append: bool = False  # 录制时接在已有步骤后面；默认替换（重新录一遍就是要这一遍）
    run_idle_sec: float = 2.0  # 在 studio 里点空跑 / 执行后，等鼠标和键盘停下几秒才开始
    pack_screenshots: bool = True  # 导出平台包时带上录制时的窗口截图（参考图、每一步的画面）
    record_chime: bool = True  # 开始 / 停止录制时响一声提示音
    assistant_sounds: bool = True  # 助手放招、飞进聊天窗时的声音
    voice_broadcast: bool = False  # 语音播报：把助手每一步的想法念出来（要先下载「语音播报」组件）
    voice_device: Literal["computer", "phone", "all"] = "all"  # 播报设备：从哪边的喇叭念
    voice_name: str = ""  # 用哪个声音（engine/voice_cast.VOICES）；空 = 跟着人格的性别
    voice_speed: Literal["slow", "normal", "fast"] = "normal"
    run_chime: bool = True  # 点空跑 / 执行时响一声提示音
    # 夜间免打扰：这段时间软件和助手弄出来的声音都不从喇叭放（engine/quiet_hours.py）；录像和直播照样有声音
    quiet_hours: bool = True
    quiet_from: str = Field(default="23:00", pattern=CLOCK)
    quiet_to: str = Field(default="08:00", pattern=CLOCK)
    update_check: bool = True  # 自动检查更新：有新版本时在设置 › 关于里提醒
    open_browser: bool = True  # 启动时用浏览器打开工作室（环境变量 CW_NO_BROWSER=1 时不打开，重启脚本用）
    # 调试模式（开发者）：调试用的界面都开，比如玩游戏时的调试窗口（画面 + 控制器认出了什么 + 日志）；平时关着
    debug_mode: bool = False


class DesktopConfig(BaseModel):
    """桌面应用（studio/cover/desktop.swift）的开关：外壳照着做，助手也能改。"""
    login: bool = True     # 开机自动启动
    notify: bool = True    # 做完、要你拿主意时弹系统通知；后台起来后外壳去要通知权限
    menubar: bool = True   # 在菜单栏显示图标


class AssistantConfig(BaseModel):
    remember: bool = True  # 记住你说过的事（人格页 › 记忆 › 关于你）
    learn: bool = True  # 从用过的软件里学经验（人格页 › 记忆 › 学会的）
    keep_virtual_display: bool = True  # 任务结束后保留虚拟显示器和上面的程序，下一件事接着用


class RecordingConfig(BaseModel):
    enabled: bool = True  # 助手做任务时自动录像（玩游戏一局一个，别的一件事一个）
    max_gb: float = 10  # 录像总大小上限，超出先删最旧的
    # 录像里要哪些声音：和喇叭那边的开关（语音播报、操作音效、夜间免打扰）各管各的
    voice: bool = True     # 语音播报（下载了那个组件才有）
    effects: bool = True   # 点击、打字、滚轮的音效


class StreamConfig(BaseModel):
    platform: str = "bilibili"  # ingest 预设 id（automation/broadcast/stream.PLATFORMS）
    url: str = ""  # ingest 服务器地址，仅自定义平台用；stream key 只存 .env 的 STREAM_KEY
    quality: str = "hd"  # 输出预设 id（stream.QUALITIES）


class LoginConfig(BaseModel):
    """网站要登录时（界面上不显示，在这里改或让助手改）。"""
    lan_https: bool = False        # 手机上输密码的页面用加密连接（自己生成的证书，手机会先提示一次）
    secrets_in_chat: bool = False  # 出门时可以在聊天软件里回账号密码（收到马上删掉那条消息）


class NetcapConfig(BaseModel):
    """抓包（docs/network-capture.md）：助手自己的网页窗口经过本机代理，记下所有请求和响应。"""
    enabled: bool = True
    keep_days: int = 3          # 抓到的记录留几天，更早的在启动时删掉
    body_max_mb: int = 8        # 一条响应正文最多存这么大，再大只记大小
    passthrough: str = ""       # 只放行不解开的网站，逗号隔开（如网银）：照常能用，看不到内容
    block: bool = True          # 拦广告、统计上报（网页更快、抓包里少噪音）
    block_allow: str = ""       # 这些网站不拦，逗号隔开（拦了以后网页不正常时加进来）
    mobile: bool = True         # 助手用着手机 / 平板时，它的网络请求也进抓包（还回去时改回来）


class AuditConfig(BaseModel):
    keep_days: int = 30  # 审计记录和截图保留多少天，更早的在启动时自动删掉


class MonitorSettings(BaseModel):
    paused: bool = False  # 全部暂停：所有监控都先别读（顶部「在盯 N 个」旁边切换）


class LLMConfig(BaseModel):
    provider: str = "ollama"  # 设置里选的服务商（infra/llm/providers.py 的 id）；都走兼容 OpenAI 的接口
    base_url: str = "http://localhost:11434/v1"  # 本地服务器的地址和端口，到 /v1 为止（默认是 Ollama 的）
    model: str = ""  # 服务上的模型名；空 = 还没配，用到模型的地方会提示
    timeout: float = 60  # 一次请求最多等几秒（本地模型写长回答可能要几十秒）
    # 要想的时候想多深（chat template 的 reasoning_effort：low / medium / high / xhigh）。实测 medium 和默认 xhigh 一样准、
    # 快三成多，而且提示词开头和不想时一样，前缀缓存共用。空 = 不带，用服务自己的默认
    reasoning_effort: str = "medium"


class PathsConfig(BaseModel):
    user_data: Path = Path("user_data")


class Config(BaseModel, extra="allow"):
    executor: ExecutorConfig = ExecutorConfig()
    studio: StudioConfig = StudioConfig()
    audit: AuditConfig = AuditConfig()
    recording: RecordingConfig = RecordingConfig()
    stream: StreamConfig = StreamConfig()
    assistant: AssistantConfig = AssistantConfig()
    desktop: DesktopConfig = DesktopConfig()
    login: LoginConfig = LoginConfig()
    netcap: NetcapConfig = NetcapConfig()
    monitor: MonitorSettings = MonitorSettings()
    llm: LLMConfig = LLMConfig()
    paths: PathsConfig = PathsConfig()

    @classmethod
    def load(cls, path: str | Path = "config.toml") -> Config:
        path = Path(path)
        if not path.exists():
            return cls()
        with path.open("rb") as f:
            return cls.model_validate(tomllib.load(f))


def _toml_value(value: str | bool | float) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_value(path: str | Path, section: str, key: str, value: str | bool | float) -> None:
    """改 config.toml 里的一项，保留其余内容和注释；没有这一段 / 这一项就补上。"""
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    new = f"{key} = {_toml_value(value)}"
    start = next((i for i, ln in enumerate(lines) if ln.split("#", 1)[0].strip() == f"[{section}]"), None)
    if start is None:
        lines += ["", f"[{section}]", new] if lines else [f"[{section}]", new]
    else:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
        set_re = re.compile(rf"^\s*{re.escape(key)}\s*=")
        commented_re = re.compile(rf"^\s*#\s*{re.escape(key)}\s*=")
        hit = next((i for i in range(start + 1, end) if set_re.match(lines[i])), None)
        if hit is None:
            hit = next((i for i in range(start + 1, end) if commented_re.match(lines[i])), None)
        if hit is None:
            lines.insert(start + 1, new)
        else:
            # 保留行尾注释（# 后面的说明）；值里不会出现 #，可以直接按 # 切
            body = lines[hit].lstrip().lstrip("#").strip()
            comment = body.split("#", 1)[1].strip() if "#" in body else ""
            lines[hit] = f"{new}  # {comment}" if comment else new
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_env(path: str | Path, key: str, value: str) -> None:
    """改 .env 里的一项（只放密钥）；没有就补上，空值 = 删掉这一行。其余行原样保留。"""
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    hit = next((i for i, ln in enumerate(lines) if ln.partition("=")[0].strip() == key), None)
    if not value:
        if hit is not None:
            del lines[hit]
    elif hit is None:
        lines.append(f"{key}={value}")
    else:
        lines[hit] = f"{key}={value}"
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def delete_section(path: str | Path, section: str) -> None:
    """删掉 config.toml 里的一整段（[section] 到下一段之前），其余原样保留。"""
    path = Path(path)
    if not path.exists():
        return
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.split("#", 1)[0].strip() == f"[{section}]"), None)
    if start is None:
        return
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    while start > 0 and not lines[start - 1].strip():
        start -= 1
    del lines[start:end]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
