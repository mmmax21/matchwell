import { act, screen, waitFor } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CHAT_POLL_MS } from "../api/hooks";
import { chatMessage, db, GREETING } from "../mocks/db";
import { server } from "../mocks/server";
import { renderApp } from "../test/render";

const raw = (t: string) => (_: string, el: Element | null) => el?.tagName === "P" && el.textContent === t;
const bubbles = () => screen.queryAllByTestId("bubble");
const texts = () => bubbles().map((b) => b.querySelector(".bubble-text")?.textContent);

afterEach(() => vi.useRealTimers());

describe("聊天", () => {
  it("新用户进入时能看到 agent 的开场白", async () => {
    renderApp("/chat");
    expect(await screen.findByText(raw(GREETING))).toBeInTheDocument();
  });

  it("发送后先出现发送中的消息，随后出现 agent 的回复，输入框已清空", async () => {
    server.use(http.post("/api/chat", async () => { await delay(50); return undefined; }));
    const { user } = renderApp("/chat");
    await screen.findByText(raw(GREETING));
    const input = screen.getByLabelText("想说的话");
    await user.type(input, "我叫小林");
    await user.click(screen.getByRole("button", { name: "发送" }));
    expect(input).toHaveValue("");
    expect(await screen.findByText("发送中…")).toBeInTheDocument();
    expect(screen.getByRole("status", { name: "正在输入" })).toBeInTheDocument();
    expect(await screen.findByText(/你是哪一年出生的/)).toBeInTheDocument();
    expect(screen.queryByText("发送中…")).toBeNull();
    expect(screen.queryByRole("status", { name: "正在输入" })).toBeNull();
    expect(texts().filter((t) => t === "我叫小林")).toHaveLength(1);
  });

  it("发送失败时消息保留并可以重试，重试成功后不重复出现", async () => {
    const { user } = renderApp("/chat");
    await screen.findByText(raw(GREETING));
    server.use(http.post("/api/chat", () => HttpResponse.error(), { once: true }));
    await user.type(screen.getByLabelText("想说的话"), "我叫小林");
    await user.click(screen.getByRole("button", { name: "发送" }));
    const retry = await screen.findByRole("button", { name: "没发出去，点一下重试" });
    expect(screen.getByText("我叫小林")).toBeInTheDocument();
    await user.click(retry);
    await waitFor(() => expect(screen.queryByRole("button", { name: /重试/ })).toBeNull());
    await waitFor(() => expect(texts().at(-1)).not.toBe("我叫小林"));     // agent 已回复
    expect(texts().filter((t) => t === "我叫小林")).toHaveLength(1);
  });

  it("请求进行中发送键不可点", async () => {
    let release!: () => void;
    server.use(http.post("/api/chat", async () => {
      await new Promise<void>((r) => { release = r; });
      return undefined;
    }));
    const { user } = renderApp("/chat");
    await screen.findByText(raw(GREETING));
    const input = screen.getByLabelText("想说的话");
    await user.type(input, "第一条");
    await user.click(screen.getByRole("button", { name: "发送" }));
    await user.type(input, "第二条");
    expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
    await waitFor(() => expect(release).toBeTypeOf("function"));
    release();
    await waitFor(() => expect(screen.getByRole("button", { name: "发送" })).toBeEnabled());
  });

  it("空白内容和超过 2000 字不能发送", async () => {
    const { user } = renderApp("/chat");
    await screen.findByText(raw(GREETING));
    const input = screen.getByLabelText("想说的话");
    const sendBtn = screen.getByRole("button", { name: "发送" });
    expect(sendBtn).toBeDisabled();
    await user.type(input, "   {Enter}  ");                             // 回车只是换行
    expect(input).toHaveValue("   \n  ");
    expect(sendBtn).toBeDisabled();
    await user.clear(input);
    await user.click(input);
    await user.paste("长".repeat(2001));
    expect(sendBtn).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("一条最多 2000 字");
    await user.type(input, "{Backspace}");
    expect(sendBtn).toBeEnabled();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("轮询取到的新消息会追加到末尾，不重复", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const seen: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.url.includes("/api/chat")) seen.push(new URL(request.url).search);
    });
    renderApp("/chat");
    await screen.findByText(raw(GREETING));
    const last = db.users.get("u_1")!.messages.at(-1)!.seq;
    db.users.get("u_1")!.messages.push(chatMessage("agent", "对了，你周末一般做什么？"));
    await act(async () => { await vi.advanceTimersByTimeAsync(CHAT_POLL_MS); });
    expect(await screen.findByText("对了，你周末一般做什么？")).toBeInTheDocument();
    expect(seen).toContain(`?after=${last}`);
    await act(async () => { await vi.advanceTimersByTimeAsync(CHAT_POLL_MS); });
    expect(texts()).toEqual([GREETING, "对了，你周末一般做什么？"]);
    server.events.removeAllListeners();
  });

  it("消息里的换行被保留；一条 3000 字的 agent 消息不产生横向滚动", async () => {
    const long = "啊".repeat(3000);
    renderApp("/chat", "new_user", { setup: () => {
      const u = db.users.get("u_1")!;
      u.messages.push(chatMessage("agent", "第一行\n第二行"), chatMessage("agent", long));
    } });
    const multi = await screen.findByText(raw("第一行\n第二行"));
    expect(multi.style.whiteSpace).toBe("pre-wrap");
    const big = screen.getByText(long);
    expect(big.style.overflowWrap).toBe("anywhere");
    expect(big.closest(".chat-list")).not.toBeNull();
  });
});
