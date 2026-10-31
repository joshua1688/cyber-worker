# 流程引擎：录制、页面锚点、执行

最小闭环：**录制 → 标注页面锚点 → 空跑 → 正式执行 → 查看截图和审计**。

> 日常使用推荐 studio 网页编辑器（`uv run cyber-worker studio`，见 [studio.md](studio.md)），同一套流程都能点着完成。本文是命令行方式，也说明了流程文件格式。

## 前置条件

- macOS 或 Windows，已执行 `uv sync`
- macOS：「系统设置 → 隐私与安全性」里，给运行命令的终端授予**屏幕录制**、**辅助功能**、**输入监控**
- Windows：目标程序如果以管理员身份运行，终端也要以管理员身份运行，否则系统不允许向它发送鼠标键盘事件
- 目标应用已登录（建议小号），窗口可以调整到你想要的尺寸
- 同一个程序开了多个窗口时，用 `--title` / 流程里的 `window.title` 指定标题里的一段文字

## 1. 录制

```bash
uv run cyber-worker record user_data/platforms/wechat/flows/moments_comment.yaml \
    --app WeChat --size 1200x900
```

窗口会被激活并调整到 1200×900。然后在窗口里正常操作；结束时点一下终端，按 `Ctrl+C`。

- 点到窗口外之后的按键不会被录进去（所以在终端按 Ctrl+C 是安全的）
- 连续打字合并成一个 `type` 步骤，组合键和回车单独成步
- 两次操作之间的间隔（≥ 0.3 秒）录成单独的 `wait` 步骤，可以直接改或删
- 坐标存的是**窗口内坐标**，同时记下缩放倍率

## 2. 编辑流程

录出来的 YAML 需要手工补三样东西（之后由 studio 完成）：

```yaml
name: moments_comment
window: {app: WeChat, width: 1200, height: 900, scale: 2.0}
variables: [comment_draft]          # ① 声明变量
variable_notes:                     # 可选：每个变量该填什么（以后大模型照着填；studio「流程设置」里每个变量下面写）
  comment_draft: 对这条朋友圈的评论，一两句话
steps:
- {id: s01, action: click, x: 540, y: 300}
- {id: s02, action: type, text: "{comment_draft}", expected_page: comment_box}   # ② 输入前必须在这个页面
- {id: s03, action: click, x: 1100, y: 820, sends: true, expected_page: comment_box}  # ③ 标记「发送」
```

规则：
- `type` 步骤和 `sends: true` 的步骤**必须**有 `expected_page`，否则执行时直接中止
- 页面还没出现时会等，最多 5 秒（每 0.3 秒重新截图核对），等不到才中止
- `sends: true` 的步骤在空跑时会被跳过，空跑到此结束

### 按图找（点击）

点击步骤可以带一张目标图。执行时先在整个窗口里找这块图，找到了点在它上面，点击处相对目标的位置和录制时一样；界面变了（列表多了一条、内容挪了）也能点中。窗口里有好几处一样的，选离录制位置最近的那个。找不到就等，最多 `timeout` 秒，超时中止这一步，**不会退回去点旧坐标**。studio 录制时会自动截目标图：点在有纹理、窗口里独一无二的地方（头像、按钮）才截，点在空白处、纯色输入框就保持固定坐标。

```yaml
- id: s01
  action: click
  x: 88                 # 录制时点的位置
  y: 172
  target:               # 目标图和它录制时所在的区域（点）
    image: 群聊.targets/s01.png
    x: 64
    y: 152
    w: 48
    h: 40
    timeout: 5          # 找不到时最多等几秒
    threshold: 0.8      # 匹配得分门槛
  use_target: false     # 可选：有目标图也按固定坐标点
```

### 按文字找（点击、悬停）

样子一样、只有字不同的东西（会话列表里的名字、菜单项「转发」「删除」），按图分不出来，按字可以。执行时先认出窗口里的字（OCR），找到这段字才点，点击处相对字的位置和录制时一样；找不到就等，最多 `timeout` 秒，超时中止，**不会退回去点旧坐标**。中止原因里会写画面里最像的那段字（「没找到文字「张三」（等了 5 秒，画面里最像的是「张三丰」）」）。

```yaml
- id: s01
  action: click
  x: 88                 # 录制时点的位置
  y: 172
  locate: text          # 定位方式：image = 按图找，text = 按文字找，coord = 固定坐标；不写就看 target / use_target
  text_target:
    text: "{好友}"       # 要找的字，可以用变量：同一个流程给不同的人发
    match: exact        # exact（默认）= 整段字一样；contains = 包含（一行字里的一部分，点在那几个字上）
    x: 64               # 可选：录制时这段字所在的区域（点）。有好几处时选离它最近的，点击处相对它的位置不变；
    y: 160              #       不写就点在找到的字正中间，好几处时选离 x, y（点击处）最近的
    w: 48
    h: 24
    region: {x: 0, y: 60, w: 260, h: 600}   # 可选：只在这块区域里找（比如只找会话列表）：更快，也不会被别处同样的字带偏
    timeout: 5          # 找不到时最多等几秒
```

规则：
- 比较时不管空格、全角半角、英文大小写（「ＯＫ，收 到」和「ok,收到」算一样），但**不做模糊匹配**：「张三丰」不算「张三」，认错字点错人比找不到危险。
- 窗口里有好几处对得上时，点离录制位置最近的那处，运行记录里写「窗口里有 N 处」。
- 文字识别用 RapidOCR（PaddleOCR 的 PP-OCRv6 模型），`uv sync` 时一起装好，模型在安装包里，不用另外下载。
- 认一个窗口要几百毫秒（字越多越慢）。记了录制时字的位置（x、y、w、h）的，先在那附近一圈里认，找不到再认整个窗口；等字出现时画面没变就不重新认。给 `region` 就只认那一块。

试一张截图里认得出哪些字、某段字能不能找到：

```bash
uv run cyber-worker ocr 截图.png --find 张三            # 整段一样
uv run cyber-worker ocr 截图.png --find 文档 --contains  # 包含
```

### 监控（`action: read`）

把窗口里框出的一块读出来，交给监控判断哪些是新的（只看不动，不碰鼠标键盘，空跑也读）：

```yaml
- id: s03
  action: read
  x: 0          # 读取区域（窗口内，点）：框住会出现新内容的那块，比如整个聊天记录区
  y: 40
  w: 400
  h: 280
  new_at: bottom  # 新内容在哪：bottom 下面（聊天记录）/ top 上面（朋友圈、动态）/ any 不固定（按热度排的评论：没见过的就算新的）
```

流程里只有「监控」和延时（一直开着的窗口）时是**只读**的：执行时只找到窗口截图，不调到前台、不改大小，不进执行器排队，你用着电脑也能读；自动运行可以选「一直」（每隔几秒）。

读出来的是一段一段：先分栏（上下贯通的面板边框、底色交界；左右两边的气泡不拆开），一栏读完再读下一栏；栏里上下挨得近、左边对齐、底色一样（同一个气泡）或者人名在他的消息正上方的几行合成一段（「阿紫 / 明早几点出发？」），会变的时间先去掉；比头像大的图片、表情记成「[图片]」占位，只记位置不看内容；头像被认成的单个字会去掉。运行记录里写「读到 12 段字、1 张图」，截图留在审计里。studio 里在添加菜单选「监控」，「在画面上框」框出区域，「新内容在」选上面 / 下面 / 不固定，「在当前画面试读」看能读到什么。

选中「监控」这一步、在下面的「自动运行」卡片里打开后（存在流程的 `auto` 里），带「监控」步骤的流程会自己隔一阵去读，和上次比出新内容，详见 `docs/studio.md`「监控 = 流程的自动运行」。

### 等待页面

```yaml
- {id: s02, action: wait_page, page: 聊天窗口, timeout: 10}   # 等页面锚点对上再往下走，超时中止
```

比固定延迟靠谱：电脑卡的时候多等一会儿，页面出来了马上继续。

## 3. 标注页面锚点

让窗口停在目标页面（例如评论框已打开），截一块**这个页面独有、内容不会变**的区域（按钮、标题栏图标，别选好友头像和正文）：

```bash
uv run cyber-worker anchor user_data/platforms/wechat/flows/moments_comment.yaml \
    comment_box --region 1040,800,120,40
```

- 区域单位是**点**（窗口内坐标），不是像素
- 锚点图片和 `*.pages.yaml` 写在流程旁边，流程里的 `pages:` 会自动填上
- 同一个页面可以加多个锚点，**全部命中**才算在这个页面上

## 4. 空跑

```bash
uv run cyber-worker run user_data/platforms/wechat/flows/moments_comment.yaml \
    --dry-run --var comment_draft=拍得真好
```

会点开、核对页面、打字，但不会发送。打完的字留在输入框里，需要你手动清掉。

## 5. 正式执行

```bash
uv run cyber-worker run user_data/platforms/wechat/flows/moments_comment.yaml \
    --var comment_draft=拍得真好
```

- 急停：`⌃⌥⌘.`（`config.toml` 的 `executor.panic_hotkey`）
- 你在用电脑时：任务开始前会等你空闲 `resume_after_idle_sec` 秒；跑起来以后你动了鼠标或键盘（动作中、延迟里都算），这次运行立即停下，不会自己接着跑
- 结果：截图在 `user_data/screenshots/<日期>/`，审计在 `user_data/state.db` 的 `audit_log` 表（`suspicious = 1` 的是页面不符或出错的）

```bash
sqlite3 user_data/state.db "select step_id, status, page_score, detail from audit_log order by id desc limit 10"
```

## 退出码

| 退出码 | 含义 |
| :---: | :--- |
| 0 | 完成，或空跑正常停在「发送」前 |
| 1 | 页面不符中止 / 执行失败 / 被你的操作打断 |
| 2 | 参数、文件或环境错误（例如不在 macOS 上） |
| 130 | 急停 |
