"""「设置 › 模型服务」里能选的服务商：只放最常用的几家，其余走「自定义（OpenAI 兼容）」。

订阅的用本机已登录的官方程序（Claude Code / Codex），只要登录（infra/llm/subscription.py）；
本地的要填 API 地址（默认地址只是起点，一般要把 localhost 换成本地服务器的 IP）；
云端的地址固定用官方的，只填 API 密钥。本地和云端都走兼容 OpenAI 的接口（infra/llm/client.py）。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Literal


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    kind: Literal["subscription", "local", "cloud", "custom"]
    base_url: str  # 默认地址（到 /v1 为止）
    logo: str | None = None  # studio/static/providers/<logo>.svg
    key_url: str | None = None  # 去哪儿拿 API 密钥
    models: list[str] = field(default_factory=list)  # 列不出模型时（有的云端不给列）用这几个
    prefer: list[str] = field(default_factory=list)  # 没选过模型时先用这几个（靠前的优先）：免费额度够助手用的
    skip: str = ""  # 列出来但不能聊天、干活的（画图、配音、转文字……）：名字对上这条正则的不给选

    def to_dict(self) -> dict:
        return asdict(self)


NOT_CHAT = r"embedding|rerank|tts|asr|whisper|speech|audio|realtime|transcribe|image|moderation|dall-e|sora"  # 不能聊天的

PROVIDERS: list[Provider] = [
    Provider("claude_sub", "Claude 订阅", "subscription", "", "claude"),
    Provider("chatgpt_sub", "ChatGPT 订阅", "subscription", "", "openai"),
    Provider("ollama", "Ollama", "local", "http://localhost:11434/v1", "ollama"),
    Provider("llamacpp", "llama.cpp", "local", "http://localhost:8080/v1", "llamacpp"),
    Provider("vllm", "vLLM", "local", "http://localhost:8000/v1", "vllm"),
    Provider("deepseek", "DeepSeek", "cloud", "https://api.deepseek.com/v1", "deepseek",
             "https://platform.deepseek.com/api_keys", ["deepseek-chat", "deepseek-reasoner"]),
    Provider("qwen", "通义千问", "cloud", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen",
             "https://bailian.console.aliyun.com/?apiKey=1", ["qwen-plus", "qwen-max", "qwen-turbo"], skip=NOT_CHAT),
    Provider("kimi", "Kimi", "cloud", "https://api.moonshot.cn/v1", "kimi",
             "https://platform.moonshot.cn/console/api-keys"),
    Provider("openai", "OpenAI", "cloud", "https://api.openai.com/v1", "openai",
             "https://platform.openai.com/api-keys", skip=NOT_CHAT),
    Provider("claude", "Claude", "cloud", "https://api.anthropic.com/v1", "claude",
             "https://console.anthropic.com/settings/keys", ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]),
    Provider("gemini", "Gemini", "cloud", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini",
             "https://aistudio.google.com/apikey",
             prefer=["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
             skip=r"tts|image|nano-banana|omni|transcribe|lyria|robotics|embedding|veo|imagen|live|aqa|computer-use"
                  r"|antigravity|deep-research"),
    Provider("custom", "自定义", "custom", "http://localhost:8000/v1"),
]

BY_ID = {p.id: p for p in PROVIDERS}


def usable(p: Provider, models: list[str]) -> list[str]:
    """能给助手用的模型，推荐的排最前。"""
    def rank(m: str) -> int:
        name = m.removeprefix("models/")
        return p.prefer.index(name) if name in p.prefer else len(p.prefer)
    return sorted((m for m in models if not (p.skip and re.search(p.skip, m))), key=rank)


# 模型名里看得出是哪家的：用那家的图标（本地服务上跑千问，图标是千问，不是 llama.cpp）
FAMILIES = (("qwen", "qwen"), ("deepseek", "deepseek"), ("kimi", "kimi"), ("moonshot", "kimi"), ("claude", "claude"),
            ("gemini", "gemini"), ("gpt", "openai"), ("o1", "openai"), ("o3", "openai"), ("o4", "openai"))
ICONS = {"qwen", "deepseek", "kimi", "claude", "gemini", "openai", "ollama", "llamacpp", "vllm"}  # static/providers 里有的


def icon_of(model: str, provider_id: str) -> str:
    """模型的图标名（static/providers/<名>.svg）：先看模型名是哪家的，认不出用服务本身的；都没有返回空。"""
    name = model.lower()
    for key, icon in FAMILIES:
        if name.startswith(key) or f"/{key}" in name or f"-{key}" in name:
            return icon
    return provider_id if provider_id in ICONS else ""


def get(provider_id: str) -> Provider:
    """不认识的（老配置里的 local 等）算「自定义」。"""
    return BY_ID.get(provider_id, BY_ID["custom"])
