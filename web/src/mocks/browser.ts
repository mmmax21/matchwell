// 开发服务器里用的假后端（浏览器 Service Worker）。
import { setupWorker } from "msw/browser";
import { handlers } from "./handlers";

export const worker = setupWorker(...handlers);
