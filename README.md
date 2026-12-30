<div align="center">

<img src="docs/assets/logo.svg" width="112" alt="">

# 赛博打工人

### 你动嘴，它动手。

别的 AI 告诉你怎么做，它直接替你做完。<br/>
自己看屏幕、点鼠标、打字，电脑和手机上的活，说一句就行。

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/macOS%20%7C%20Windows-支持-brightgreen.svg)](#三分钟用起来)

**简体中文** · [English](README.en.md)

**[三分钟用起来](#三分钟用起来)** · [完整说明](docs/product.md)

<a href="docs/assets/promo/promo.mp4"><img src="docs/assets/promo/promo.webp" width="100%" alt="赛博打工人宣传视频：看它操作电脑和手机、查资料、剪视频、聊天、发消息"></a>

<sub>▶ 点一下看高清视频（55 秒，演示动画）</sub>

</div>

<table>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/computer.jpg" alt="自己打开计算器算出结果"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/phone.jpg" alt="替你刷手机，挑出好笑的"></td>
</tr>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/video.jpg" alt="剪短视频并配好封面"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/search.jpg" alt="查好价格做成表格"></td>
</tr>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/voice.jpg" alt="语音聊天随时打断"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/persona.jpg" alt="有性格、会升级的角色"></td>
</tr>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/post.jpg" alt="写好回复，你点头才发"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/daily.jpg" alt="到点自动做事、盯消息"></td>
</tr>
</table>

## 这些活，交给它

| 你说一句 | 它去做 |
| :--- | :--- |
| 「3000 块以内的手机，帮我挑三个」 | 上网查最新价格，比好了做成表格给你 |
| 「这个视频太长，剪短点」 | 去掉停顿和废话，剪完连**封面都配好** |
| 「帮我刷 10 分钟抖音，好笑的留给我」 | 在你手机上一条条刷，挑出好笑的 |
| 「把这个视频发到小红书」 | 写好标题和文案，打开网页发出去 |
| 「每天早上 9 点告诉我天气」 | 说一次，以后天天准时来 |
| 「盯着家庭群，有人找我就说一声」 | 有新消息告诉你，回复也先拟好 |

## 为什么用它

**🖐️ 真的动手，不是光说。** 你平时怎么用软件，它就怎么用：看屏幕、点按钮、打字。软件不用专门适配，换个新的也能上手。

**📱 电脑手机都能管。** 安卓手机插上线，它就能替你点。你人不在电脑前，拿手机也能叫它干活。

**🎙️ 直接开口说。** 像打电话一样聊，随时插嘴打断，它马上停下来听你的。

**🎭 有脾气，会成长。** 性格、口头禅、长相都由你定。干成的活越多，等级越高，从「炼气」一路修到「飞升」。

**👀 每一步都看得见。** 它在点哪、在想什么，直播窗里清清楚楚。做过的事随时能翻出来看。

**🔒 你的东西留在你手里。** 能用自己电脑上的模型，不用交出任何账号密码。

**🔁 教一遍，以后一键搞定。** 重复的活录一次就能反复用，还能打包发给朋友。

还有：玩游戏、开直播，在飞书、钉钉、QQ、Telegram 里遥控，把写代码的活派给 Claude Code 和 Codex。

## 放心让它干

- **不跟你抢**：你一动鼠标，它就停手。
- **一键叫停**：macOS 按 `⌃⌥⌘.`，Windows 按 `Ctrl+Alt+Shift+.`。
- **不发错人**：发之前先核对，对不上就停下来问你。
- **不乱说话**：它自己拟的回复和评论，你点头了才发。

## 三分钟用起来

**电脑（苹果芯片的 Mac，系统 14.2 以上）**

1. [下载安装包](https://github.com/joshua1688/cyber-worker/releases/latest/download/cyber-worker.dmg)，打开后把「赛博打工人」拖进「应用程序」。
2. 第一次打开会被系统拦住：到「系统设置 › 隐私与安全性」，在最下面点「仍要打开」。
3. 照着窗口里的提示开好权限，浏览器会自动打开，它会**手把手教你用**。
4. 接一个模型：设置 › 模型服务。本地模型、云端 API、Claude 或 ChatGPT 订阅，都行。

**手机（安卓 8.0 以上）**

[下载 App](https://github.com/joshua1688/cyber-worker/releases/latest/download/cyber-worker.apk) 装上，打开后扫电脑上的二维码（助手窗口右上角 ⋯ › 连手机）。手机和电脑要连同一个 Wi-Fi。

<details>
<summary><b>Windows，或者想改代码：从源码运行</b></summary>

先装好 [uv](https://docs.astral.sh/uv/)，然后：

```bash
git clone https://github.com/joshua1688/cyber-worker.git
cd cyber-worker
uv sync
cp config.example.toml config.toml && cp persona.example.md persona.md && cp .env.example .env
uv run cyber-worker studio
```

Mac 上还要到「系统设置 › 隐私与安全性」，允许「屏幕录制」「辅助功能」「输入监控」。

</details>

然后跟它说第一句话：**「打开计算器，算一下 128 × 36」**。

## 你可能想问

**要花钱吗？** 软件免费开源。用本地模型不花钱，用云端模型按服务商的价格算。

**我的内容会传出去吗？** 用本地模型，交给模型的内容不会离开你的网络。用云端模型，会发送做这件事需要的内容。

**会不会封号？** 有可能，很多平台限制自动化操作。先用小号试，风险自己承担。

**有什么不做？** 批量注册、刷量、发广告、带节奏，一律不做。

## 一起来

正在做：按你的作息自己刷动态、点赞，越用越像你说话，玩更复杂的 3D 游戏。

想了解每个功能的细节、路线图和代码结构，看[完整说明](docs/product.md)。欢迎提 Issue 和 PR，截图里别带真实好友的头像、名字和聊天内容。

<div align="center">

**觉得有意思，点个 ⭐ Star，让更多人不用自己上班。**

<sub>仅供个人学习和研究，请遵守各平台规则和当地法律 · [MIT License](LICENSE)</sub>

</div>
