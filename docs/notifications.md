# 推送：连接聊天机器人（设计，定于 2026-11-15）

> 状态：**代码已写，待实测**（界面：列表用第 6 轮，管理和添加用第 3 轮；定稿汇总 https://claude.ai/artifact/MUNkXwD12vz8zJp9iLtTfP）。
> 业界叫法：通知渠道 / 集成（notification channels / integrations）。放在 **设置 › 推送**，不单独占顶部导航。

## 做什么

把助手连到用户常用的聊天软件，**双向**：

| 方向 | 内容 |
|---|---|
| 推出去 | 助手问你问题；审核里有待处理的；任务做完了（结果、用时）；任务失败了（原因、怎么修）；开播了（直播间链接）；每局录像（缩略图、得分） |
| 回过来 | 在聊天软件里直接回答助手的提问、批准 / 拒绝审核、给助手派任务（等同于在助手小窗里说话） |

## 界面（选定）

- **设置 › 推送**：已连接的机器人列表，每行只有平台图标、名字、状态（双向 / 仅推送），点进去管理；下面「添加机器人」。
- **管理一个机器人**（第 3 轮样式）：顶部平台图标、名字、「已连接 · 双向」，右侧「发测试消息」「删除」；「推什么」每类一行开关带一句说明（助手问你问题 / 审核里有待处理的 / 任务做完了 / 任务失败了 / 开播了 / 每局录像）；「回过来」一行开关（在聊天软件里给助手派任务）。
- **添加机器人**（第 3 轮样式）：6 个平台网格，每个带「双向 / 仅推送」小字（飞书推荐）；选中后下方三步说明 + 要填的项（飞书：App ID、App Secret）+「连接」，自动连上并发测试消息；一行隐私提示（密钥只存本机，内容会经过该平台）。

## 平台（按优先级）

| 平台 | 方向 | 连接方式 | 为什么 |
|---|---|---|---|
| 飞书 | 双向 | 长连接（WebSocket），不需要公网地址 | 先做 |
| 企业微信群机器人 | 仅推送 | Webhook | 简单，国内常用 |
| 自定义 Webhook | 仅推送 | HTTP POST JSON | 兜底，接任何系统 |
| 钉钉 | 双向 | Stream 模式（长连接） | 之后 |
| Telegram / Discord | 双向 | Bot API 长轮询 / Gateway | 之后 |

## 规则

- **发送规则不变**：通过机器人回复，照样走现有规则；模型自己写的、要发给别人的话仍先进审核。
- **密钥**：存 `.env`（同大模型密钥），界面只显示末尾几位，不进日志、不进 `.cwpack`。
- **隐私提示**：第一次连接时说明推送内容（截图、对话）会经过第三方平台。
- **Mac / Windows 通用**：纯网络协议，不依赖平台。

## 代码放哪

```
engine/ports/notify.py        端口：Notice、Inbound、Channel（send / start(on_message) / stop / state）
engine/notify.py              Notifier：事件 → 渠道（按订阅的事件类型过滤）；inbound → LiveRunner.say 或审核（「发 N」/「不发 N」）；
                              从聊天软件派的任务做完，结果回到原会话
infra/notify/base.py          PushOnly / TwoWay（第一次收到消息时绑定会话 target）
infra/notify/im.py            飞书、钉钉：REST 发消息（access token），收消息走 inbound.py 子进程（SDK 长连接）
infra/notify/inbound.py       长连接子进程：lark-oapi WebSocket、dingtalk-stream Stream 模式
infra/notify/telegram.py      Telegram Bot API（getUpdates 长轮询）
infra/notify/discord.py       Discord Bot（REST 发消息 + 轮询频道新消息）
infra/notify/webhook.py       企业微信群机器人、自定义 Webhook
infra/notify/platforms.py     平台定义（名称、步骤、字段）+ build()
studio/routes/notify.py       GET/POST /api/notify、PATCH/DELETE /api/notify/{id}、POST …/test
config: [notify.<id>] platform / name / events / inbound / target / 非密钥字段；.env 的 NOTIFY_<ID>_<FIELD> 存密钥
```

## 怎么做（按顺序）

1. ✅ 端口 + 分发 + 自定义 Webhook。
2. ✅ 企业微信群机器人（markdown + 录像缩略图）。
3. ✅ 飞书双向（长连接；审核用文字指令「发 N」/「不发 N」，消息卡片按钮 ⬜）。
4. ✅ 设置 › 推送界面。
5. ✅ 钉钉（Stream 模式）、Telegram（长轮询）、Discord（REST 轮询，未用 Gateway）。
