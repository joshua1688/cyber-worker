// 恢复出厂设置的确认窗（设置 › 关于 › 重置）。真正清空由桌面应用来做：后台记下以后它会停掉后台、移走数据、重新打开自己
const WIPED = "角色和人格、聊天和记忆、工作流、录像和视频、网站登录、所有设置、模型密钥、系统权限";

export function askReset() {
  document.querySelector(".reset-dialog")?.close();
  const dlg = document.createElement("dialog");
  dlg.className = "reset-dialog";
  dlg.innerHTML = `<div class="dialog-head"><h3>要恢复出厂设置吗？</h3></div>
    <div class="dialog-body"><b>会清空</b><p>${WIPED}</p><b>不会动</b><p>你电脑上别的文件，Claude、ChatGPT 的账号</p>
      <div class="reset-note">数据会先移到系统回收站<span data-size></span>，需要时还能找回</div></div>
    <div class="dialog-foot"><button type="button" class="btn" data-ui="close" data-close autofocus>取消</button>
      <button type="button" class="btn danger" data-command="app.reset">清空并重置</button></div>`;
  document.body.append(dlg);
  dlg.addEventListener("close", () => dlg.remove());
  dlg.addEventListener("click", (e) => { if (e.target === dlg || e.target.closest("[data-close]")) dlg.close(); });
  dlg.showModal();
  api("GET", "/api/desktop/data").then(({ bytes }) => { dlg.querySelector("[data-size]").textContent = `（${fileSize(bytes)}）`; }, () => {});  // 数不出来就不写
}

Commands.on("app.reset", async () => {
  await Commands.server("app.reset");
  location.replace("/static/reset.html");  // 浏览器里记的东西由那一页清：这一页的程序还在跑，清了又会写回去
  return "";
});
