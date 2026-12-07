import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";
import "./styles/base.css";

async function start() {
  if (import.meta.env.VITE_USE_MOCK) {
    const { worker } = await import("./mocks/browser");
    await worker.start({ onUnhandledFrame: "bypass", quiet: true });
    // 假后端的数据在页面内存里，刷新就回到初始状态。地址里带 ?mock=<场景> 时直接进入那个场景并登录。
    const { applyScenarioFromUrl } = await import("./mocks/scenario");
    applyScenarioFromUrl();
  }
  const { App } = await import("./App");
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void start();
