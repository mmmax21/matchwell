/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// mock：用假后端（MSW 在浏览器里拦截 /api）；real：把 /api 代理到本地的后端（阶段 3b）
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  define: { "import.meta.env.VITE_USE_MOCK": JSON.stringify(mode === "mock") },
  server: mode === "real" ? { proxy: { "/api": "http://localhost:8000" } } : {},
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
  },
}));
