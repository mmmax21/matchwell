import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { addDays, formatDay, shanghaiDate } from "../lib/time";
import { db, setMatchStatus } from "../mocks/db";
import { server } from "../mocks/server";
import { renderApp } from "../test/render";

const PAGE = "/matches/m_7/availability";
const today = () => shanghaiDate(new Date());

async function open() {
  const view = renderApp(PAGE, "both_yes");
  await screen.findByRole("button", { name: "徐汇" });        // 区的列表已加载
  return view;
}

describe("填空闲时间", () => {
  it("表格从明天开始共 14 行，点格子可选可取消", async () => {
    const { user } = await open();
    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(14);
    expect(rows[0]).toHaveAttribute("data-date", addDays(today(), 1));
    expect(rows[13]).toHaveAttribute("data-date", addDays(today(), 14));
    const weekend = rows.filter((r) => r.classList.contains("avail-weekend"));
    expect(weekend.length).toBeGreaterThanOrEqual(4);
    const cell = screen.getByRole("button", { name: `${formatDay(addDays(today(), 1))} 晚上` });
    expect(cell).toHaveAttribute("aria-pressed", "false");
    await user.click(cell);
    expect(cell).toHaveAttribute("aria-pressed", "true");
    await user.click(cell);
    expect(cell).toHaveAttribute("aria-pressed", "false");
  });

  it("没选时间、没选区、微信号不合法时都不能提交", async () => {
    const { user } = await open();
    const submit = screen.getByRole("button", { name: "提交" });
    const wechat = screen.getByLabelText(/你的微信号/);
    expect(screen.getByText("确认见面后才会给对方看。")).toBeInTheDocument();
    await user.type(wechat, "lin_2026");
    await user.click(screen.getByRole("button", { name: "徐汇" }));
    expect(submit).toBeDisabled();                                   // 没选时间
    await user.click(screen.getByRole("button", { name: `${formatDay(addDays(today(), 2))} 下午` }));
    expect(submit).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "徐汇" }));
    expect(submit).toBeDisabled();                                   // 没选区
    await user.click(screen.getByRole("button", { name: "徐汇" }));
    for (const bad of ["1abcdef", "ab", "lin 2026", "a".repeat(5)]) {
      await user.clear(wechat);
      await user.type(wechat, bad);
      expect(submit).toBeDisabled();
    }
    expect(screen.getByText(/微信号是 6 到 20 位/)).toBeInTheDocument();
    await user.clear(wechat);
    await user.type(wechat, "Lin-2026_x");
    expect(submit).toBeEnabled();
  });

  it("提交的请求体和接口约定一致，成功后回到卡片页", async () => {
    const { user, router } = await open();
    await user.click(screen.getByRole("button", { name: `${formatDay(addDays(today(), 3))} 晚上` }));
    await user.click(screen.getByRole("button", { name: `${formatDay(addDays(today(), 1))} 上午` }));
    await user.click(screen.getByRole("button", { name: `${formatDay(addDays(today(), 1))} 晚上` }));
    await user.click(screen.getByRole("button", { name: "静安" }));
    await user.click(screen.getByRole("button", { name: "徐汇" }));
    await user.type(screen.getByLabelText(/你的微信号/), "lin_2026");
    await user.click(screen.getByRole("button", { name: "提交" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/matches/m_7"));
    expect(db.matches.get("m_7")!.lastBody).toEqual({
      slots: [
        { date: addDays(today(), 1), period: "morning" },
        { date: addDays(today(), 1), period: "evening" },
        { date: addDays(today(), 3), period: "evening" },
      ],
      districts: ["徐汇", "静安"],
      wechat_id: "lin_2026",
    });
    expect(await screen.findByText(/等对方回复/)).toBeInTheDocument();
  });

  it("状态不对返回 409 时回到卡片页并提示", async () => {
    const { user, router } = await open();
    setMatchStatus("m_7", "waiting_availability");                 // 已经在别的设备上填过了
    await user.click(screen.getByRole("button", { name: `${formatDay(addDays(today(), 1))} 上午` }));
    await user.click(screen.getByRole("button", { name: "徐汇" }));
    await user.type(screen.getByLabelText(/你的微信号/), "lin_2026");
    await user.click(screen.getByRole("button", { name: "提交" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/matches/m_7"));
    expect(await screen.findByText("状态已经更新了")).toBeInTheDocument();
    expect(await screen.findByText(/等对方回复/)).toBeInTheDocument();
  });

  it("后端返回 422 时显示它的说明并留在本页", async () => {
    server.use(http.post("/api/matches/:id/availability", () =>
      HttpResponse.json({ error: { code: "invalid", message: "这个微信号看起来不对" } }, { status: 422 })));
    const { user, router } = await open();
    await user.click(screen.getByRole("button", { name: `${formatDay(addDays(today(), 1))} 上午` }));
    await user.click(screen.getByRole("button", { name: "徐汇" }));
    await user.type(screen.getByLabelText(/你的微信号/), "lin_2026");
    await user.click(screen.getByRole("button", { name: "提交" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("这个微信号看起来不对");
    expect(router.state.location.pathname).toBe(PAGE);
  });
});
