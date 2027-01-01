// 会员登录要用的官方程序：没有就装一份（和 设置 › 智能体 装的是同一份）。引导和 设置 › 模型服务 都用
export const PROGRAM = { claude_sub: "claude", chatgpt_sub: "codex" };  // 服务商 → 智能体

// 装到好为止；回空是装好了，不然是出了什么错
export async function installProgram(provider) {
  const agent = PROGRAM[provider];
  try {
    let { data } = await Commands.call("agent.install", { agent });
    for (;;) {
      const row = data?.agents?.find((a) => a.key === agent);
      if (row && row.state !== "installing") return row.state === "no" ? row.error || "没装上：检查网络，再试一次" : "";
      await new Promise((r) => setTimeout(r, 1500));
      data = await api("GET", "/api/agents");
    }
  } catch (e) {
    return e.message || "没装上：检查网络，再试一次";
  }
}
