import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { MatchStatus } from "../api/types";
import { db, proposedPlan, setMatchStatus } from "../mocks/db";
import { server } from "../mocks/server";
import { renderApp } from "../test/render";
import { planText } from "./MatchCard";

const CARD = "/matches/m_7";
const loaded = () => screen.findByRole("heading", { level: 2, name: "阿哲" });

function countPosts(path: string) {
  const n = { value: 0 };
  server.events.on("request:start", ({ request }) => {
    if (request.method === "POST" && new URL(request.url).pathname === path) n.value += 1;
  });
  return n;
}

describe("配对卡片", () => {
  it("卡片里照片是第一个内容", async () => {
    renderApp(CARD, "deciding");
    const name = await loaded();
    const photos = screen.getByRole("region", { name: "照片" });
    const summary = screen.getByText(/阿哲 31 岁/);
    expect(photos.compareDocumentPosition(name) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(photos.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(photos).getAllByRole("img")).toHaveLength(2);
  });

  it("没有共同点和不确定项时，这两块的标题都不出现", async () => {
    renderApp(CARD, "deciding", { setup: () => setMatchStatus("m_7", "deciding", { match_points: [], uncertain: [] }) });
    await loaded();
    expect(screen.queryByText("你们的共同点")).toBeNull();
    expect(screen.queryByText("还不确定的地方")).toBeNull();
  });

  it("对话默认折叠，展开后我方在右、对方在左", async () => {
    const { user } = renderApp(CARD, "deciding");
    await loaded();
    const toggle = screen.getByRole("button", { name: /两位 agent 的对话/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveTextContent("2 轮");
    expect(screen.queryByText(/他周末常去爬山/)).toBeNull();
    await user.click(toggle);
    const theirs = screen.getByText(/他周末常去爬山/).closest("li")!;
    const mine = screen.getByText(/你家那位周末一般怎么过/).closest("li")!;
    expect(mine).toHaveClass("mc-turn-mine");
    expect(theirs).toHaveClass("mc-turn-theirs");
  });

  it("点愿意见面：按钮变为不可点，成功后显示等待对方", async () => {
    server.use(http.post("/api/matches/:id/decision", async () => { await delay(50); return undefined; }));
    const { user } = renderApp(CARD, "deciding");
    await loaded();
    await user.click(screen.getByRole("button", { name: "愿意见面" }));
    expect(screen.getByRole("button", { name: "正在提交…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "这次不了" })).toBeDisabled();
    expect(await screen.findByText(/你已经做了决定，等对方回复/)).toBeInTheDocument();
    expect(db.matches.get("m_7")!.lastBody).toEqual({ decision: "yes" });
  });

  it("点这次不了要先确认；确认后发送的请求体恰好是 {decision: 'no'}", async () => {
    const bodies: string[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST") bodies.push(await request.clone().text());
    });
    const { user } = renderApp(CARD, "deciding");
    await loaded();
    await user.click(screen.getByRole("button", { name: "这次不了" }));
    const dialog = screen.getByRole("dialog", { name: "确定吗？对方不会知道是谁做的决定" });
    expect(bodies).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "再想想" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(screen.getByRole("button", { name: "这次不了" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "确定，这次不了" }));
    expect(await screen.findByText(/你已经做了决定/)).toBeInTheDocument();
    expect(bodies).toEqual(['{"decision":"no"}']);
    server.events.removeAllListeners();
  });

  it("连点两次只发一个请求", async () => {
    const posts = countPosts("/api/matches/m_7/decision");
    renderApp(CARD, "deciding");
    await loaded();
    const yes = screen.getByRole("button", { name: "愿意见面" });
    fireEvent.click(yes);
    fireEvent.click(yes);
    expect(await screen.findByText(/你已经做了决定/)).toBeInTheDocument();
    expect(posts.value).toBe(1);
    server.events.removeAllListeners();
  });

  it("返回 409 时提示并重新加载，显示新的状态", async () => {
    server.use(http.post("/api/matches/:id/decision", () => {
      setMatchStatus("m_7", "ended");                    // 后台已经推进了
      return HttpResponse.json({ error: { code: "not_your_turn", message: "现在不能这么做" } }, { status: 409 });
    }));
    const { user } = renderApp(CARD, "deciding");
    await loaded();
    await user.click(screen.getByRole("button", { name: "愿意见面" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("状态已经更新了");
    expect(await screen.findByText("这次没有匹配成功")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "愿意见面" })).toBeNull();
  });

  it("其他错误显示提示，按钮恢复可点", async () => {
    server.use(http.post("/api/matches/:id/decision", () => HttpResponse.error()));
    const { user } = renderApp(CARD, "deciding");
    await loaded();
    await user.click(screen.getByRole("button", { name: "愿意见面" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "愿意见面" })).toBeEnabled());
  });

  it("confirm_plan 显示方案，点可以后进入等待", async () => {
    const { user } = renderApp(CARD, "confirm_plan");
    await loaded();
    expect(screen.getByText(planText(proposedPlan()))).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "可以" }));
    expect(await screen.findByText(/等对方回复/)).toBeInTheDocument();
    expect(db.matches.get("m_7")!.lastBody).toEqual({ accept: true });
  });

  it("arranged 才显示微信号并可复制；之前的状态页面里没有微信号", async () => {
    const before: MatchStatus[] = ["deciding", "waiting_other", "availability", "waiting_availability", "confirm_plan", "waiting_plan"];
    for (const s of before) {
      const view = renderApp(CARD, "deciding", { setup: () => setMatchStatus("m_7", s, { plan: proposedPlan() }) });
      await loaded();
      expect(document.body.textContent).not.toContain("azhe_2026");
      expect(screen.queryByText(/微信/)).toBeNull();
      view.unmount();
    }
    const { user } = renderApp(CARD, "arranged");
    await loaded();
    expect(screen.getByText("azhe_2026")).toBeInTheDocument();
    expect(screen.getByText(/第一次见面选人多的公共场所/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "复制" }));
    expect(await navigator.clipboard.readText()).toBe("azhe_2026");
    expect(screen.getByRole("button", { name: "已复制" })).toBeInTheDocument();
  });

  it("自己约的时候提示加微信自己约", async () => {
    renderApp(CARD, "arranged", { setup: () =>
      setMatchStatus("m_7", "arranged", { plan: { date: null, period: null, district: null, self_arranged: true } }) });
    expect(await screen.findByText("你们的时间没对上，加个微信自己约吧")).toBeInTheDocument();
    expect(screen.getByText("azhe_2026")).toBeInTheDocument();
  });

  it("ended 只显示结果的一句话", async () => {
    renderApp(CARD, "ended");
    expect(await screen.findByText("这次没有匹配成功")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "照片" })).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.queryByText(/阿哲 31 岁/)).toBeNull();
    expect(screen.queryByRole("button", { name: /两位 agent 的对话/ })).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("页面任何状态下都不出现“拒绝”“原因”字样", async () => {
    const all: MatchStatus[] = ["deciding", "waiting_other", "availability", "waiting_availability", "confirm_plan",
      "waiting_plan", "arranged", "feedback", "ended"];
    for (const s of all) {
      const view = renderApp(CARD, "deciding", { setup: () =>
        setMatchStatus("m_7", s, { plan: proposedPlan(), wechat: s === "arranged" ? "azhe_2026" : null }) });
      await loaded();
      if (s === "deciding") fireEvent.click(screen.getByRole("button", { name: "这次不了" }));
      if (s !== "ended") fireEvent.click(screen.getByRole("button", { name: /两位 agent 的对话/ }));
      expect(document.body.textContent).not.toMatch(/拒绝|原因/);
      view.unmount();
    }
  });

  it("倒计时到期后显示已到期并重新加载卡片", async () => {
    let gets = 0;
    server.events.on("request:start", ({ request }) => {
      if (request.method === "GET" && new URL(request.url).pathname === "/api/matches/m_7") gets += 1;
    });
    renderApp(CARD, "deciding", { setup: () =>
      setMatchStatus("m_7", "deciding", { deadline: new Date(Date.now() + 800).toISOString() }) });
    await loaded();
    expect(screen.getByRole("timer")).toHaveTextContent("还剩 1 分钟");
    await waitFor(() => expect(screen.getByRole("timer")).toHaveTextContent("已到期"), { timeout: 2000 });
    await waitFor(() => expect(gets).toBe(2));
    server.events.removeAllListeners();
  });
});
