"""常用的 MCP 服务器（设置 › MCP › 添加 上面那一排）：每项说明去哪拿密钥、要填什么，填完拼成标准配置。
只放业界最常用的几个，助手自己已经会的（读网页、上网搜、操作浏览器、记忆、本机文件）不放。"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable
from dataclasses import dataclass, field

FIRST = "第一次会自动下载 Node.js"  # 用 npx 启动的：电脑上没 Node.js 时先下


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    placeholder: str = ""
    secret: bool = False
    default: str = ""


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    blurb: str                       # 卡片上的一句：能做什么
    steps: tuple[str, ...]
    fields: tuple[Field, ...]
    build: Callable[[dict], dict] = field(repr=False)
    icon: str = ""                   # 品牌图标（app_icons 里的名字）；空 = 用 symbol 画个线条图标
    symbol: str = "link"
    links: tuple[tuple[str, str], ...] = ()
    # 只看不改的工具（名字，可以带 *）：很多服务不声明 readOnlyHint，没声明的会被当成会改东西、每次先问用户
    read_only: tuple[str, ...] = ()

    def reads_only(self, tool: str) -> bool:
        return any(fnmatch.fnmatchcase(tool, p) for p in self.read_only)

    def spec(self, values: dict) -> dict:
        missing = [f.label for f in self.fields if not str(values.get(f.key) or f.default).strip()]
        if missing:
            raise ValueError(f"还没填：{'、'.join(missing)}")
        filled = {f.key: str(values.get(f.key) or f.default).strip() for f in self.fields}
        return {**self.build(filled), "title": self.name, "catalog": self.id, **({"icon": self.icon} if self.icon else {})}



CATALOG: tuple[Entry, ...] = (
    Entry("amap", "高德地图", "查路线、地点、天气",
          ("打开 高德开放平台，登录后在「应用管理」里建一个应用，添加 Key（服务平台选「Web 服务」）",
           "把 Key 填进来，自动连上"),
          (Field("key", "Key", "高德 Web 服务 Key", secret=True),),
          lambda v: {"url": f"https://mcp.amap.com/mcp?key={v['key']}"},
          icon="高德地图", links=(("高德开放平台", "https://console.amap.com/dev/key/app"),),
          read_only=("*",)),  # 查路线、地点、天气，生成导航链接：都不改东西
    Entry("github", "GitHub", "看仓库、提 issue",
          ("打开 GitHub 令牌设置，新建一个令牌，选好能看哪些仓库、能做什么",
           "把令牌填进来，自动连上"),
          (Field("token", "令牌", "github_pat_…", secret=True),),
          lambda v: {"url": "https://api.githubcopilot.com/mcp/", "headers": {"Authorization": f"Bearer {v['token']}"}},
          icon="GitHub", links=(("GitHub 令牌设置", "https://github.com/settings/personal-access-tokens/new"),)),
    Entry("notion", "Notion", "读写你的笔记",
          ("打开 Notion 集成设置，新建一个内部集成，复制它的密钥",
           "在集成的「访问权限」里选上要让助手读写的页面",
           f"把密钥填进来，自动连上（{FIRST}）"),
          (Field("token", "密钥", "ntn_…", secret=True),),
          lambda v: {"command": "npx", "args": ["-y", "@notionhq/notion-mcp-server"], "env": {"NOTION_TOKEN": v["token"]}},
          icon="Notion", links=(("Notion 集成设置", "https://www.notion.so/profile/integrations"),),
          read_only=("API-get-*", "API-retrieve-*", "API-post-search", "API-post-database-query", "API-query-*")),
    Entry("feishu", "飞书", "读写文档、多维表格",
          ("打开 飞书开放平台，建一个「企业自建应用」，在「凭证与基础信息」里复制 App ID 和 App Secret",
           "在「权限管理」里开通要让助手用的权限（文档、多维表格、消息），再发布一个版本",
           f"把两个填进来，自动连上（{FIRST}）"),
          (Field("app_id", "App ID", "cli_…"), Field("secret", "App Secret", "App Secret", secret=True)),
          lambda v: {"command": "npx", "args": ["-y", "@larksuiteoapi/lark-mcp", "mcp", "-a", v["app_id"], "-s", v["secret"]]},
          icon="飞书", links=(("飞书开放平台", "https://open.feishu.cn/app"),),
          # 工具名形如 docx.v1.document.rawContent（也可能写成下划线）：查、列、读内容的只看
          read_only=("*.list", "*_list", "*.get", "*_get", "*.search", "*_search", "*getNode", "*get_node",
                     "*rawContent", "*raw_content", "*batchGetId", "*batch_get_id")),
    Entry("rail12306", "12306", "查车次、余票",
          (f"不用账号，点连接就行（{FIRST}）",
           "只查车次、余票、经停站，买票还是你自己在 12306 上买"),
          (),
          lambda v: {"command": "npx", "args": ["-y", "12306-mcp"]},
          icon="铁路12306", read_only=("*",)),
)

CUSTOM = "custom"  # 最后一格「自定义」：粘贴配置、命令或网址（infra/mcp/paste.py）


def find(entry_id: str) -> Entry | None:
    return next((e for e in CATALOG if e.id == entry_id), None)


def as_dict(e: Entry) -> dict:
    return {"id": e.id, "name": e.name, "blurb": e.blurb, "steps": list(e.steps), "icon": e.icon, "symbol": e.symbol,
            "links": [list(x) for x in e.links],
            "fields": [{"key": f.key, "label": f.label, "placeholder": f.placeholder, "secret": f.secret,
                        "default": f.default} for f in e.fields]}
