// 助手窗（固定右下角，和 Agent 对话）+ 直播窗（默认并排在它左边，只在页面内拖动，只用来看）。
// 直播窗放虚拟屏的真实画面。任务在 automation/live.py：先找能复用的工作流，有就填上变量回放，没有才新建、边做边录。
// 每个页面都有（第一次做人格测试的 /init 除外）；聊天记录在后台，换页、刷新都还在。
// 各部分是 ES 模块，在 assistant/ 里（按原来的顺序依次执行，见 assistant/index.js）。第一次做人格测试的 /init 不加载。
// 上一页助手窗的样子由 assistant-look.js 先摆出来，真的画好了再换上（assistant/resume.js）；没加载成就收掉它
if (!location.pathname.startsWith("/init")) import("/static/assistant/index.js").catch((e) => { window.dropAssistLook?.(); throw e; });
