# 操作电脑：读界面、点击、打字、滚动、找相似的、借窗口、选文件、听声音

从 CLAUDE.md 原样搬来，只加了小标题和换行。改了这块功能，就改这里。

## 没说滚哪块时对着哪里滚

Wheel position (2026-12-25): with no ref, `MacApp._content_point` takes the median of the controls last read; on a web page only those inside `page_frame()` count, because after scrolling the rest left are the tab and address bars, which do not scroll.

## 打开的程序居中

Opened programs are centred on the virtual display (plan item 40, `live.place` / `centred`, `EDGE`; `Driver.frame` / `Driver.resize`: too big → move onto the virtual display first, shrink there, centre; refused → top-left; `MacApp` restores the size before the position on close).

## 安全地动手、编号稳定

Acting safely: `MacApp` never repeats a delivered action on its own. AXPress that returned ok but changed nothing, or returned `AX_BUSY` (-25204, the program didn't answer but may have pressed), sets `_unsure`; only a deliberate second click / key on the same thing, after the model looked again, goes to the front.
Only apps built with iOS tech (`_ios_app`, they say pressed but ignore it) keep the automatic fallback.
Checkbox state is part of the text (`TOGGLE_ON` / `TOGGLE_OFF`, stripped by `unmark`), so a toggle counts as a change.
Refs are stable (`MacApp._refs`: same control, same number, never reused, across programs too); `LiveRunner._act` re-reads before acting and `target_moved` refuses a ref whose control changed since the model decided. A program that redraws every control after each action (board cells, cards in hand: all refs change) is handled by `relocated`: the old ref is gone and exactly one control on screen has the same name, so the action goes on with the new ref; several same-named ones still stop (before this, every `steps` batch in 扫雷 / 数独 / 斗地主 stopped after the first click and the lessons taught the model never to batch). 「界面变了」 is no longer a reason to learn a lesson (`lessons._DETOUR`) and lessons that quote it are dropped (`_OUR_WORDS`).

## 后台鼠标事件

Coordinate mouse events (`_click_in_window`, `mouse_event` for `hold` / `drag`, `hover_at`) go through `automation/io/mac_post.Gesture`: a focus record to the target process only (`SLPSPostEventRecordTo`, window becomes key inside its app, not raised, front app untouched), then on press a stamped move + an off-screen (-1, -1) primer click, then every event stamped (window 51/91/92, pid 40, phase 0, subtype 7, gesture id 58, `CGEventSetWindowLocation` window-local on macOS 27+) and posted with `SLEventPostToPid`; falls back to `CGEventPostToPid` when SkyLight is missing.
The window is the pid's on-screen window under the point (`_gesture_at`). Web-view content now gets long press and drag in the background (measured on 练习长按滑动: hold 1.50 s, swipe 4→8, cursor and front app unchanged); `CGEventPostToPid` alone never reached it. AX stays first for ordinary controls.

## 滚动条、练习程序

Scrollbars show only while scrolling (`.is-scrolling` from `common.js`, `@property --sb`). Practice apps for these: 练习拨号盘 / 练习乱序拨号盘 / 练习长按滑动 in ~/Applications.

## 读界面的上限

Reads are bounded (`Budget`: `WALK_NODES`, `WALK_SECONDS`; `AX_TIMEOUT`); a cut read never counts as a change (`Look.whole`, `differs`: only the part both reads covered is compared, so a press that didn't land is not taken for a success); `elements` ranks focused / `find` hits, then dialogs, then controls, then text, shows them in screen order, and `screen_note` says what was left out or unread.
Open menus are listed first (`AXMenuItem`, closed submenus skipped). `AXConfirm` is checked like a press. A task that touched more than one program is done but not saved (`Recording.mixed`: a workflow records one window, so its clicks would replay in the wrong place).

## 等画面变

`MacApp._changed` leaves as soon as the screen changes and only waits the full time when it doesn't.

## Lookalike candidates

Lookalike candidates (2026-12-04, detection + priors + Set-of-Mark ranking + act-verify-backtrack): `automation/agent/tools/candidates.py` `ranked` (drag_look grip: `locate_all` + the `locate_many` box merged by IoU `SAME_BOX`, the goal itself dropped `GOAL_OVERLAP`, `MacApp.in_sentence` drops prompt icons (AXImage inline, or a one-line text container `LINE_TALL` since `alt=""` images are skipped by AX), then `marked` numbered boxes → `zoom.rank_marked` scores → order) and `order` (single click_look); `_drag_look` tries the next candidate when the probe shows nothing followed (`TRIES` 3), the result says how many there were.
Check before pressing (2026-12-15): a single `click_look` crops the chosen candidate with its surroundings, boxed, and asks `zoom.is_it` what it is and whether it is the thing looked for (`automation/agent/tools/confirm_pick`, `LiveRunner.is_it`, `TRIES` 3): clearly something else → next candidate, none left → nothing is pressed and the result names what it was (it once took the heart under a video for the comment icon because that page had none); unsure / no model → pressed as before; `all` and `task` are not checked.
When the page changed after a single click the result says to compare with the screen first.
General puzzle helpers (2026-12-11, general abilities, never one level): `automation/vision/coherence.fit_zero(frames, at)` for `sweep_look`: one slider moves parts of a picture either by rotation (unwrapped with `warpPolar` around the moving area's centre, out to the frame edge) or translation (median Farneback workflow turned to axis 0); for every candidate seam column (`GAP` offsets) each frame's offset across it (FFT cross-correlation, circular for rotation), a robust line over slider positions (`_line`, `FIT`, `TOL`, `TURN`), zero crossing with inliers on both sides and the picked frame among the `CHECK` best joined; seams vote (`AGREE`, `LEAD`); frames shrunk to `SIDE`.
The tool slides there and asks `_looks_right` once; None / not right → the model's contact-sheet pick as before. `automation/vision/jigsaw.arrange(img, cells)` (relative edge compatibility, best-swap local search, `GAIN` / `STEP` / `LEAD`) and drag_look `restore: true` (`drag_cells`: one drag per round, re-read, until whole or nothing changes; `swapped_pair` kept for two-tile swaps). click_look's `task` description says grid questions go by `task` + `all`.
Measured on 80 real photos: swap 77 right / 3 unsure / 0 wrong; coherence on 150 synthetic cases 5 wrong (mostly 2 frames off), hence the model check.

## File chooser

File chooser (2026-12-10): planner tool `choose_file` {path} (`automation/agent/tools/files.FileTools`, traits acts / not replayable, form in `engine/planner/tools/screen.py`: full path only) picks one local file in the system open panel; files under a hidden folder are copied to `user_data/file_picks/<time>/` first. macOS driver `automation/io/mac/file_panel` (`FilePanelMixin.choose_file` / `panel_open` on `MacApp`): AX only, no keys (keys posted to a background sandboxed app never reach its out-of-process NSOpenPanel, measured with Cmd+Shift+G and 「/」): find the window / sheet with AXIdentifier `open-panel`, select the sidebar row whose name is `display_name` of the nearest path prefix, then AXOpen each level in the file area (`items`: AXGroup / AXRow / AXCell with AXOpen outside the sidebar, the rightmost same-named one; wait until the shown names change before the next level); AXOpen's return code is unreliable (-25205 on success), the panel closing is the success test. `screen_note` adds `PANEL_NOTE` while a panel is open; planner.md / wechat SKILL.md say use it, never Cmd+Shift+G or the search box.
Measured on TextEdit: 1.7 s for a file two folders deep.
Not on Windows yet (the tool says so and asks the user).

## Listening

Listening (2026-12-09, speech-to-text for voice messages): `automation/listen.record(start_tap, act)` = record-until-silence over a per-app audio tap (`Recording`: RMS ≥ `LOUD` per chunk; nothing within `WAIT_START` → not heard; `QUIET` after the last loud chunk → done; `MAX_SECONDS` → `cut`; `PAD` kept); `infra/speech/service.SpeechService` is the one shared recogniser (lazy SenseVoice load, `IDLE` unload, `resample` to 16 kHz, lock; wired as `LiveRunner.speech` in `server`); planner tool `listen` (`automation/agent/tools/listen.py` `ListenTools`: `target` ref or `look` → click while `audio_tap` (`app_audio`, `mac_audio.AppAudioTap` by `driver.pid()`) records, transcript fenced with `as_data`; no model → `NO_MODEL` asks the user; form check in `tools/show.py`, traits acts / rereads / not replayable); 设置 › 功能组件 「语音识别」 (feature `speech`; 视频分析 lists it in `Feature.needs`: downloaded along with it when missing, not counted in its size, not deleted with it; deleting 语音识别 is allowed and 视频分析 then shows 下载 again). Measured: load 0.65 s, then 0.07 s per sentence.
Monitors never click, except for the voice messages of someone being coached (see Voice messages in chats).

## Human-like input

Human-like input (2026-12-09): `automation/act/human.py` is shared by replays and the assistant: `aim` (2-D Gaussian inside the inner `INNER` 80 % of the control, spread ∝ size × `SPREAD` × `HandProfile.steady`, tiny controls centre), lognormal `settle` / `press_dwell` / `double_gap` / `key_dwell` / `key_flight` (slower after spaces / punctuation `WORD_PAUSE`, short bursts), `typing_plan` (CJK in groups of `GROUP` chars like IME commits), `HandProfile.of(name, talk, lively)` = a fixed hand per persona name, faster for talkative / lively. Replays: `mouse.click(size=)` spreads within the target (`landing`, `runner._size_of` from image / text targets, `OFF_MAX`), `keyboard.type_text` follows `typing_plan`, `PynputInput.click` / `type_char` / combos hold for a dwell, Windows `type_char` too.
One landing point per operation (2026-12-15): `MacApp.landing(ref, part)` picks it, `_aim` reuses it while the control hasn't moved (`SAME_PLACE`), `_operation` clears it afterwards; the cursor (`common.landing_box`, `_at_ref`, `_at_part`) goes to that point, never the control's centre, so the drawn pointer doesn't jump on press.
On phones / tablets the point falls on the button's visible content (`ui_tree._content`: the largest icon or text leaf inside, never another button's area; `Item.tap`), not anywhere in its padded frame. Assistant: `MacApp._click_in_window` settle + dwell + double gap, `_aim` for AXPress fallbacks / `click_with`, `_post_text` holds the key; typing pace is human only in chat apps (chat apps have strict risk control, elsewhere speed doesn't matter): `ScreenTools._type_text` uses `typing_plan` when `chatty(program)` (`studio/wiring/planner.chatty`: the program's skill chain contains `social-chat`), else the old fast `TYPE_GAP`; `LiveRunner.hand_of` from the stored persona (`server._hand`).
Tests that check where a click lands use `helpers.Steady` (gauss → 0).

## Click self-correction

Click self-correction (2026-12-14): `automation/io/mac/click_ways` remembers per program (`CLICK_WAYS`, by `kind_key` = role + subrole + DOM classes) the kinds of control where AXPress did nothing and a real click worked, so later ones of that kind get the real click directly; `MacApp.click(ref, part)` / `click_part` aim the real click at the words that do the action (`part_rect`, e.g. 「点击查看」 in 「共 4 条回复，点击查看」, picked by `continuation.clickable_words`) and try a second point on them once when the first changed nothing; read_all opens folds with it and the live cursor goes there (`mac_live._at_part`).
Read cards (2026-12-14, board https://claude.ai/artifact/F9STfwxjEkz1WGKuRcNaar pick A): message blocks carry `reply` (drawn indented under the comment above, `blocks.js runOf`, `.ui-replies`), `to` (only when replying to a reply), `likes`, `replies`, `avatar` (http URL from the site's API, letter underneath); `feed_record.tidy_text` drops IP regions and button words stuck to text.
No 「网络」 page.

Scrolling to the edge by swipes (2026-12-26): the end is reached only after `EDGE_STILL` (2) swipes in a row without a change. One is not enough: in a list of look-alike cards a fling that lands exactly one card further looks unmoved.

Another copy of a program the user has open (2026-12-28): `open` with `new: true` → `driver.open_copy` starts a second process (`open -n`) and touches only that one, so the user's windows (a terminal with something running) are never typed into; at the end only its own process quits. Browsers (`programs.opens_web`: the bundle declares http) and programs whose second process exits within `COPY_WAIT` allow one copy only: the step fails with `ONE_COPY` and the assistant asks to borrow. macOS only for now.

## 命令行窗口（终端）

`io/mac/console.py`（`ConsoleMixin`）+ `agent/tools/console.py`。认法不看程序名：字改不了的 `AXTextArea`，而且这个程序底下真挂着终端设备（`terminal(pid)`）。

- 敲字、按键发真的按键，只发给它自己的进程；按回车前先等敲的字显示出来（不回显的等 `TAKEN_WAIT`）。`read_back` 不核对。
- `press_key`、`wait` 以后 `console_output` 等它出完：前台又是 shell 就是跑完了；别的程序在前台、光标停在有字的一行后面是在等输入；光标在空行上就接着等（回车最多 `RUN_WAIT`，`wait` 最多 `WAIT_MAX`）。只交回上次以后新出来的内容，换行照原样。
- 全部内容一次读得到，`read_all` 不滚。`LONG_LINES` 行以上的放进 `run.found`，交差时 `attach: "found"` 由程序原样附上。
- `type` 带 `enter: true`：打字、回车、拿结果一次做完；再带 `watch`，新内容里一出现那几个字就回来（放在 `steps` 里紧接着按 ctrl+c）。命令行里不查「要输入的内容画面上没有」。
- 长图（`agent/tools/console_shot.py`）：每行的位置问系统（`bounds`），滚到哪按第一行画在哪算（`origin`，画面对齐到整行，和滚动条差几个点），一屏屏截、按位置拼，重叠处逐像素核对；对不上写 `SHOT_SHORT`。没写 `start` 从最近那条命令截起。
- 会删东西的命令（`engine/shell_risk.py` 拆开看执行的是哪个程序：`rm`、`find -delete`、`git clean`、包在 `bash -c`、`xargs`、`sudo` 里的，脚本语言的删除函数）执行前由程序弹红色确认卡片，写的就是那条命令；同一条点过「删除」不再问。没答、说别的都不执行；定时任务里直接不执行；按方向键翻出来的旧命令按 Enter 前也查。删东西的任务不存成工作流。脚本文件里面写了什么看不到。
- 自己画界面的程序（Codex、Claude Code 这类对话程序、各种菜单）：`draws_screen` 看它有没有接管按键、光标后面有没有状态栏。它停下来 = 字和数字 `SCREEN_QUIET` 秒没变（`words`：转圈、飘雪花不算在变，跳秒算），还在干活最多接着等到 `SCREEN_WAIT`。多行的话用 ctrl+j 换行，在同一条里发出去；打完字隔 `ENTER_GAP` 再按回车。
- 选择菜单（`engine/tui.py`）：一列对齐、有一行带箭头的就是，不认是哪个程序，带不带序号、选项下面有没有说明都行。结果里列出每一项和箭头停在哪，提醒模型没交代过就用 `ask_user` 问；`type` 写序号或那一项的字，程序逐格挪过去、核对箭头真在那一项才按回车。同意一条会删东西的命令，也先弹红色确认。
- 占满整屏的程序，终端里只留得住一屏：回答比一屏长时，`console_pages.py` 用翻页键往上翻，按重叠的行拼到刚发出去的那句为止，再翻回最底下；`read_all` 翻到它自己的开头。输入框空着时光标后面的灰字是提示、建议的下一句，读成「（输入框空着）」。
- 操控命令行智能体的做法写在技能 `cli-agent`；和它对话的任务不存成工作流。
- 画面上只列最后 `SCREEN_LINES` 行。给过的保密内容回显时换成圆点。
- 另开一份程序：窗口已经有了就只接着等，不再开（`app_windows.open`）。

## 表单控件和「点了到底变没变」（2026-12-31）

- **灰的**：按钮、下拉、勾选框的 AXEnabled 是 False 就在名字后写「（灰的，按不了）」（`ax.grey_mark`）；点了它没反应，说明原因并让换一个（`agent/click_notes`）。
- **下拉框**：列成「下拉框（名字）：现在的值」。`steps` 里点开下拉再打字，当成选那一项（`agent/step_merge.tidy`）；开新的之前先收起上一个，不然读到的是它的选项。
- **同名的东西**（`agent/same_name.py`）：画面上有两三处名字一样的（聊天标题和会话列表里那一行；后面带人数、最后一条消息的也算），给模型的清单里每一处写明「同名的有 2 处，这是右边靠上、单独的一处」或「…列表里的一条」，点完的结果也写明点的是哪一处，点错了它自己看得出来。超过三处的（每条都有的「回复」）、数字、图标不标；一块和它里面的字算同一处。
- **勾选框、单选框**：和旁边同名的字合成一条；自己没名字的拿旁边的字当名字，都没有写「没写名字的勾选框」（`io/mac/toggle_labels`）。打分表格里没名字的按「行 · 列」叫（`grid`），一排一样的符号写第几个（`numbered`）。这些状态字不算「哪一个」，不触发「有好几个同名的」（`checks.STATE_NOTES`）。浏览器标签页不参加。
- **只能选的输入框**（日期、城市）：字改不了的写「不能打字，点开了选」；点它、或者点光标已经在里面的框，除了放光标还往窗口发一次真的点击，日历才弹得出来（`app_input.click`）。空框里的灰字提示也写出来，格式要求先看得到。
- **收着的一段**（折叠的说明、更多）：网页上写「（收着的，点开才看得到里面）」/「（展开着）」（`ax.fold_mark`，看属性名单里有没有 AXExpanded，值谁都读得出 False）。
- **输入框没名字**：拿左边挨着的字、没有就拿正上方的字当名字（`toggle_labels.captions`）。
- **滚一屏差一条边到底**：剩下的不到这一屏的 `SLIVER` 就顺手滚完（`agent/paging.turn`），不停在 99%。
- **翻过去的编号还能用**：`io/mac/listed.py` 记着列过的控件（最多 2000 个）。模型点一个不在当前画面上的编号时，核对它还在这个窗口、自己的字和同一行的字都没变，对得上就滚过去点，对不上照旧说不在了（长列表会复用同一行）。付钱、发布这些检查在 `checks.with_listed`、`agent/listed_refs.py` 里补上它的名字，照样拦。
- **网页连着往下滚**：电脑网页上往同一边滚第二下时，程序接着滚几屏（`agent/scroll_ahead.py`，最多 6 屏 / 20 秒 / 3500 字），路上新出现的控件带编号按顺序整段交给模型；指定了滚哪一块、`edge` 的不接。要从整列里比出来、数出来的（`keep_scrolling.whole_needed`）第一下就接着滚，一口气到底（`WHOLE`）。滚到底、底下还有「加载更多」的也替它接着点（`LOADS` 次，「下一页」不点）；没替它点的，结果里写「底下还有「加载更多」没点」，不说下面没有了（`place_words`）。模型刚滚到、还没看到的那一屏也一起交给它（`Run.told_refs`）。手机、平板的在 `keep_scrolling.py`。
- **按样子拖**（`drag_look`）：按轮廓对准只用在大小差不多的一对上（`look_image.alike`，拼图块对缺口）；裁剪框、选择框套住小得多的东西时按目标的中心拖，比中的是要挪的那块自己（`itself`）也不算。从按下到松手没挪到 `STAYED` 点的说「几乎没挪」，不说成弹回原处。
- **按了没用**：助手的浏览器是 WebKit。网页上不支持「按」的东西（普通文字、折叠标题 `AXSummary`）叫它 AXPress 也返回成功，其实没动静：先看它的动作名单里有没有 AXPress（`ax.can_press`），没有就直接真点；勾选、展开的状态 `FLIP_WAIT` 内没变也补一次真点（`app_input.click`、`ax.state_of`）。
- **日期框、滑块**：`io/mac/value_fields.py`。列成「输入框（从哪天起，日期，写成 2027-01-05，空的）」，点它再打字，程序一格一格加减到要的数再读回来核对（不受系统地区格式影响）。自己在走的滑块（播放进度）不列。
- **网页里自带滚动的小框**（条款、清单）：`io/mac/inner_scroll.py`。控件树里没有滚动区；报着位置、命中测试却点到别的东西的行就是滚出去的，紧挨着的那行在框里，滚轮对着它滚。「滚到底」先滚指明的那个框；整页滚不动时滚页面上唯一的小框。真点之前也用命中测试核对（`covered`）：选项藏在小下拉框没露出来的那截里，先滚出来再点，不会点到下面的东西上。
- **弹出的卡片**（popover，QQ 点群名的资料卡）：开在借来的窗口上面、比它小的新窗口原地用，不搬、不设成当前窗口、点之前不在外面垫一下，不然它自己就关了（`app_borrowed.pops_over`）。收起来了回到原来的窗口，不算窗口没了。
- **网页传文件**：助手自己的浏览器里不弹窗口，`io/mac/page_upload.py` 直接把文件交给网页（2027-01-01）。网页要文件时浏览器写 `user_data/uploads/<进程号>/request.json`，程序克隆一份文件、写 `answer.json`，浏览器收下。不走 `cwbrowser://`：网页也能发那种地址，会骗走本机文件；克隆是因为浏览器直接读桌面、文稿会弹系统的权限窗口。用户接手时（`lent`）照常弹窗口；网页跳走、关标签页就作废；留下的文件浏览器下次启动时清。等文件时 `_looks` 多一行「网页在等你选文件」，不然点了上传会被当成没反应。
- **选文件窗口**（别的程序）：`io/mac/file_panel.py`。助手的浏览器里，网站临时造的、没放进页面的文件框由 `browser.swift` 的 `KEEP_FILE_INPUT` 留住，不然选文件慢几秒它就被回收，选好的文件悄悄丢掉。智能标点也关着（`WebAutomaticDashSubstitutionEnabled` 这几项）：它会把网页自己插的 `<!-- -->` 改坏，上传占位换不成图。填好的表单附图前先把光标放到正文末尾（`body_end`），传没传好看正文全文（`body_text`）。从最右一栏往回找，只认刚打开的那一栏里的；窗口已经停在那个文件夹就直接选。系统文件夹按各种语言的叫法都认（窗口跟那个程序的语言走）。
- **网页弹的框**：`alert` / `confirm` / `prompt` 是挂在窗口上的对话框（`browser.swift` 的 `ask`），字和按钮助手都读得到、点得到。
- **没变化**：看得见的字没变时再看两样才说「画面没有变化」：整个窗口（连画面外）多出来的字（`ChangesMixin.news`），点的那一处像素变没变（`spot_changed`）。变色、打勾的切换以前会报「没变化」，模型再点一次就取消了。
- **新内容在下面**：点完网页变长、底边在画面外，提示往下滚（`grew_below`）。


## 自己的浏览器：后台点击、悬停、写富文本

- `cover/browser.swift` 的 `PageView` 接受窗口没激活时的第一下点击，所以 `_needs_primer()` 对它是否：别的程序在真点击前要在屏幕外垫一下，网页常在真点击之后才收到那一下，会把刚点开的菜单收掉、让编辑框丢光标。
- 后台的鼠标移动系统不交给网页：浏览器自己收下，转给网页的跟踪对象（tracking area owner）。网页只理活动窗口里的移动；`_window_awake()` 看程序里有没有键盘焦点，没有就先在画面外按一下。
- `hover` 写 `look`（哪张图）换成 `hover_look`（`agent/tools/hover_scan.py`）：先稀稀地试横着还是竖着，再停 `STOPS` 处，每处按 `LEVELS` 换几个高低，把弹出来的字按顺序收齐；弹不出字就说数可能直接写在图上。
- 正在写网页里的多行框（`web_editor()`）时，点别的东西用真点击，不用系统的「按」（会把焦点抢走，加粗、列表落空）。点完焦点还在框里、画面没变，算格式按钮按上了（`click_notes.WRITING`），`steps` 接着打字。
- 没点过输入框就打字：光标已经在哪个框里就写哪个（双击表格弹出来的编辑格）。

## 一格一个字的框

验证码、取件码这种每格只收一个字的框：模型照常把整串打进第一格，核对时发现框里只剩第一个字，就由 `io/mac/split_boxes.py` 把同一排、一样大的小格子从左到右一格放一个字，读回来都对才算成。格子数和字数不一样、框太宽（超过 90 点）、字里有空格的不动，照旧报「对不上」。
