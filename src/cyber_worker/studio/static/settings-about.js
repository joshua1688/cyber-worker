// 设置 › 关于：版本和更新、文件在哪、重新看引导、恢复出厂。settings.js 打开设置时 import 进来。
function updateCard(u) {
  const notes = (u.notes || []).map((n) => `<li>${escapeHtml(n)}</li>`).join("");
  return `<div class="about-new">
      <b>有新版本 ${escapeHtml(u.version)}</b>
      ${notes ? `<ul>${notes}</ul>` : ""}
      <div class="about-new-acts"><button type="button" class="btn sm primary" data-command="update.install" data-toast>更新</button></div>
    </div>`;
}

export function view(data, row, sw) {
  const path = (p) => p ? `<code class="path">${escapeHtml(p)}</code>` : `<span class="muted">没有（只改内存）</span>`;
  return `
    <div class="set-group about-brand">
      <img class="about-logo" src="/static/logo.png" alt="">
      <b class="about-name">赛博打工人 <span class="brand-tag">Studio</span></b>
      <span class="about-version">版本 ${escapeHtml(data.version)}</span>
      <p class="about-slogan">只属于你的「贾维斯」</p>
      ${data.update ? updateCard(data.update) : `<p class="about-update"><span class="ok">${icon("check")}已是最新版本</span>·<button type="button" class="link" data-command="update.check" data-toast>检查更新</button></p>`}
    </div>
    <div class="set-group">
      ${row("自动检查更新", "每天看一次，有新版本时助手会告诉你", sw("update_check"))}
      ${row("配置文件", "这里的设置都保存在这个文件里", path(data.config_path))}
      ${row("数据目录", "工作流、截图、审计记录都在这里", path(data.user_data))}
      ${row("新手引导", "重新教一遍怎么用助手、怎么连手机；各页的说明也会再出现一次",
        `<button type="button" class="btn sm" data-ui="tour" id="tour-again">${icon("help")}重新看引导</button>`)}
      ${data.can_reset ? row("恢复出厂设置", "清空所有数据，从头开始", `<button type="button" class="btn sm danger-ghost" data-command="app.reset_ask">重置</button>`) : ""}
    </div>`;
}
