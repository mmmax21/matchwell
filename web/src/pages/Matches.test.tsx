import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { addMatch, db, endedOverrides, matchCard } from "../mocks/db";
import { renderApp } from "../test/render";

describe("配对列表", () => {
  it("列表把需要我操作的排在前面，并显示对应的话", async () => {
    // deciding 场景里已有 m_7（等我决定）和更早的 m_3（已结束）
    renderApp("/matches", "deciding", { setup: () => {
      const t = Date.now();
      addMatch(matchCard("m_a", "arranged", { other: { nickname: "小周", photos: [] } }), { createdAt: t + 3000 });
      addMatch(matchCard("m_b", "waiting_other", { other: { nickname: "小吴", photos: [] } }), { createdAt: t + 2000 });
      addMatch(matchCard("m_c", "confirm_plan", { other: { nickname: "小郑", photos: [] } }), { createdAt: t - 20 * 86400_000 });
      addMatch(matchCard("m_d", "waiting_plan", { other: { nickname: "小王", photos: [] } }), { createdAt: t - 30 * 86400_000 });
      addMatch(matchCard("m_e", "ended", endedOverrides("这次时间没对上")), { createdAt: t - 40 * 86400_000 });
    } });
    const list = await screen.findByRole("list");
    const rows = within(list).getAllByRole("link");
    const texts = rows.map((r) => r.textContent);
    expect(texts[0]).toMatch(/^阿哲等你决定 · 还剩 1 天 23 小时/);
    expect(texts[1]).toMatch(/^小郑等你确认见面方案/);
    expect(texts.slice(2)).toEqual([
      expect.stringMatching(/^小周已约好/),
      expect.stringMatching(/^小吴等对方决定/),
      expect.stringMatching(/^阿哲这次没有匹配成功/),
      expect.stringMatching(/^小王等对方回复/),
      expect.stringMatching(/^阿哲这次时间没对上/),
    ]);
    expect(rows[0]).toHaveClass("mrow-mine");
    expect(rows[1]).toHaveClass("mrow-mine");
    expect(rows[2]).not.toHaveClass("mrow-mine");
    expect(rows[0]).toHaveAttribute("href", "/matches/m_7");
  });

  it("没有配对时显示和首页一致的话", async () => {
    renderApp("/matches", "in_pool_waiting");
    expect(await screen.findByText("正在等更多人加入，匹配开始时会通知你")).toBeInTheDocument();
    expect(db.matches.size).toBe(0);
  });

  it("还在聊的新用户没有配对时，说的是现在的状态而不是待办", async () => {
    renderApp("/matches", "new_user");
    expect(await screen.findByText("我们接着聊，聊完就可以开始匹配")).toBeInTheDocument();
    expect(screen.queryByText("我有个问题想问你")).toBeNull();
  });
});
