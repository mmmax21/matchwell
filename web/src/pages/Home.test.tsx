import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { db, type Scenario } from "../mocks/db";
import { renderApp } from "../test/render";

const me = () => db.users.get("u_1")!;
const photo = () => me().photos.push({ id: "p_x", bytes: new Uint8Array(1), type: "image/png" });

type Case = [name: string, scenario: Scenario, setup: (() => void) | undefined, text: string, to: string | null];

const cases: Case[] = [
  ["decide", "deciding", undefined, "有一位可能合适的人，来看看吧", "/matches/m_7"],
  ["confirm_plan", "confirm_plan", undefined, "见面的时间和地点有方案了，确认一下", "/matches/m_7"],
  ["availability", "both_yes", undefined, "你们都愿意见面，说说你什么时候有空", "/matches/m_7/availability"],
  ["feedback", "feedback", undefined, "见面怎么样？花十秒钟告诉我", "/matches/m_7/feedback"],
  ["chat", "new_user", undefined, "我有个问题想问你", "/chat"],
  ["photo", "new_user", () => { me().chatPending = false; }, "还差一张照片就可以开始了", "/profile"],
  ["没有待办：还在聊", "new_user", () => { me().chatPending = false; photo(); }, "我们接着聊，聊完就可以开始匹配", "/chat"],
  ["没有待办：等人", "in_pool_waiting", undefined, "正在等更多人加入，匹配开始时会通知你", null],
  ["没有待办：匹配中", "ended", undefined, "正在帮你留意合适的人，有消息会告诉你", null],
  ["没有待办：暂停", "in_pool_waiting", () => { me().stage = "paused"; }, "匹配已暂停", "/settings"],
  ["没有待办：停用", "in_pool_waiting", () => { me().stage = "blocked"; }, "你的账号已停用，暂时不能继续使用。", null],
];

describe("首页", () => {
  it.each(cases)("%s：首页显示对应的话并能点进去", async (_name, scenario, setup, text, to) => {
    const { user, router } = renderApp("/", scenario, { setup });
    expect(await screen.findByText(text)).toBeInTheDocument();
    const card = screen.getByRole("region", { name: "现在要做的事" });
    const link = card.querySelector("a");
    if (to === null) {
      expect(link).toBeNull();
      return;
    }
    expect(link).not.toBeNull();
    await user.click(link!);
    await waitFor(() => expect(router.state.location.pathname).toBe(to));
  });

  it("有称呼时打招呼带上称呼", async () => {
    renderApp("/", "in_pool_waiting");
    expect(await screen.findByText("小林，你好")).toBeInTheDocument();
  });
});
