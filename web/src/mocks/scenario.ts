// 只在假后端模式下用：从地址里的 ?mock=<场景> 进入预设场景，
// 并把 mockFlow 挂到 window.__mock 上，方便端到端测试模拟"对方做了什么"。

import { auth } from "../api/client";
import { MOCK_TOKEN, resetMockDb, SCENARIOS, type Scenario } from "./db";
import { mockFlow } from "./handlers";

declare global {
  interface Window {
    __mock?: typeof mockFlow & { reset: (s: Scenario) => void };
  }
}

export function applyScenarioFromUrl(): void {
  window.__mock = { ...mockFlow, reset: (s) => { resetMockDb(s); auth.set(MOCK_TOKEN); } };
  const url = new URL(window.location.href);
  const name = url.searchParams.get("mock");
  if (name === null) return;
  if ((SCENARIOS as readonly string[]).includes(name)) {
    resetMockDb(name as Scenario);
    auth.set(MOCK_TOKEN);
  } else {
    console.warn(`没有叫 ${name} 的场景，可用的有：${SCENARIOS.join("、")}`);
  }
  url.searchParams.delete("mock");
  window.history.replaceState(null, "", url.pathname + url.search + url.hash);
}
