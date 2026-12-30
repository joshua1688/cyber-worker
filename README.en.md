<div align="center">

<img src="docs/assets/logo.svg" width="112" alt="">

# cyber-worker

### You say it. It does it.

Other AIs tell you how. This one just gets it done.<br/>
It reads the screen, clicks and types on your computer and your phone. All you do is ask.

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-brightgreen.svg)](#up-and-running-in-three-minutes)

[简体中文](README.md) · **English**

**[Get started in three minutes](#up-and-running-in-three-minutes)** · [Full documentation (Chinese)](docs/product.md)

<a href="docs/assets/promo/promo.mp4"><img src="docs/assets/promo/promo.webp" width="100%" alt="Promo video: it operates a computer and a phone, looks things up, edits video, chats and sends messages"></a>

<sub>▶ Click for the HD video (55 seconds, animated demo)</sub>

</div>

> The app is called 赛博打工人 ("cyber worker"), and its interface is in Chinese only for now.

<table>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/computer.jpg" alt="Opens the calculator and works out the answer"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/phone.jpg" alt="Scrolls your phone for you and keeps the funny ones"></td>
</tr>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/video.jpg" alt="Trims a video and makes its cover"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/search.jpg" alt="Compares prices and puts them in a table"></td>
</tr>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/voice.jpg" alt="Voice chat you can interrupt at any time"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/persona.jpg" alt="A character with a personality that levels up"></td>
</tr>
<tr>
<td width="50%"><img width="100%" src="docs/assets/promo/post.jpg" alt="Drafts the reply, sends it only when you say yes"></td>
<td width="50%"><img width="100%" src="docs/assets/promo/daily.jpg" alt="Does things on schedule and watches your messages"></td>
</tr>
</table>

## Hand these over

| You say | It does |
| :--- | :--- |
| "Pick me three phones under ¥3000" | Looks up current prices online, compares them and gives you a table |
| "This video is too long, cut it down" | Removes the pauses and filler, and **makes the cover too** |
| "Scroll Douyin for 10 minutes and save me the funny ones" | Goes through the videos on your phone one by one and picks out the funny ones |
| "Post this video to Xiaohongshu" | Writes the title and caption, opens the site and posts it |
| "Tell me the weather every morning at 9" | Say it once, and it shows up on time every day |
| "Watch the family group and tell me if anyone needs me" | Lets you know about new messages, with a reply already drafted |

## Why use it

**🖐️ It really does the work.** It uses software the way you do: looking at the screen, clicking buttons, typing. Apps need no special integration, so it can pick up a new one too.

**📱 Computer and phone.** Plug in an Android phone and it can tap for you. Away from your desk? Give it jobs from your phone.

**🎙️ Just talk.** Chat as if you were on a call. Cut in whenever you like, and it stops at once to listen.

**🎭 It has a personality, and it grows.** You decide its character, catchphrases and looks. The more jobs it finishes, the higher it climbs, through the ranks of a Chinese cultivation fantasy, from Qi Refining all the way to Ascension.

**👀 You can see every step.** The live window shows where it is clicking and what it is thinking, and you can look back at past jobs any time.

**🔒 Your things stay yours.** It can run on a model on your own computer, and you never hand over an account password.

**🔁 Teach it once, then one click.** Record a repetitive job once and reuse it as often as you like, or package it up for a friend.

It also plays games, live-streams, takes orders through Feishu, DingTalk, QQ and Telegram, and hands coding work to Claude Code and Codex.

## Safe to leave it to

- **It won't fight you for the mouse**: move it, and it stops.
- **One shortcut stops everything**: `⌃⌥⌘.` on macOS, `Ctrl+Alt+Shift+.` on Windows.
- **It won't message the wrong person**: it checks who it is before sending, and stops to ask if something doesn't match.
- **It won't speak out of turn**: replies and comments it writes itself are sent only after you approve them.

## Up and running in three minutes

**Computer (Mac with Apple silicon, macOS 14.2 or later)**

1. [Download the installer](https://github.com/joshua1688/cyber-worker/releases/latest/download/cyber-worker.dmg), open it and drag 赛博打工人 into Applications.
2. macOS blocks it the first time. Go to System Settings › Privacy & Security, scroll to the bottom and click **Open Anyway**.
3. Follow the window's prompts to grant permissions. Your browser then opens by itself, and the app **walks you through the basics**.
4. Connect a model under 设置 › 模型服务 (Settings › Model services). A local model, a cloud API, or a Claude or ChatGPT subscription all work.

**Phone (Android 8.0 or later)**

[Download the app](https://github.com/joshua1688/cyber-worker/releases/latest/download/cyber-worker.apk), install it, open it and scan the QR code on your computer (assistant window, top right ⋯ › 连手机, "Connect phone"). Both must be on the same Wi-Fi.

<details>
<summary><b>On Windows, or want to change the code? Run it from source</b></summary>

Install [uv](https://docs.astral.sh/uv/) first, then:

```bash
git clone https://github.com/joshua1688/cyber-worker.git
cd cyber-worker
uv sync
cp config.example.toml config.toml && cp persona.example.md persona.md && cp .env.example .env
uv run cyber-worker studio
```

On a Mac, also allow Screen Recording, Accessibility and Input Monitoring under System Settings › Privacy & Security.

</details>

Then give it its first job: **「打开计算器，算一下 128 × 36」** ("Open the calculator and work out 128 × 36").

## You might be wondering

**Does it cost anything?** The software is free and open source. Local models cost nothing; cloud models are billed at the provider's rates.

**Does my content get sent anywhere?** With a local model, what the model reads never leaves your network. With a cloud model, whatever the job needs is sent to it.

**Could my account get banned?** Possibly. Many platforms restrict automation. Try it with a spare account first, at your own risk.

**What won't it do?** Bulk sign-ups, fake engagement, spam or opinion manipulation. None of it, ever.

## Join in

In the works: browsing and liking posts on its own around your daily routine, sounding more like you the more you use it, and playing more complex 3D games.

For feature details, the roadmap and the code structure, see the [full documentation](docs/product.md) (in Chinese). Issues and PRs are welcome. Please keep real friends' avatars, names and chats out of your screenshots.

<div align="center">

**Like the idea? Leave a ⭐ Star and help more people skip work.**

<sub>For personal study and research only. Please follow each platform's rules and your local laws · [MIT License](LICENSE)</sub>

</div>
