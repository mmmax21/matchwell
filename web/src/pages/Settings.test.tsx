import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { auth } from "../api/client";
import { db, MOCK_TOKEN } from "../mocks/db";
import { renderApp } from "../test/render";

describe("设置", () => {
  it("暂停和恢复后页面显示相应的状态", async () => {
    const { user } = renderApp("/settings", "in_pool_waiting");
    expect(await screen.findByText("正在帮你匹配")).toBeInTheDocument();
    expect(screen.getByText("暂停后不会有新的配对，已经在进行的照常继续。")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "暂停匹配" }));
    expect(await screen.findByText("匹配已暂停")).toBeInTheDocument();
    expect(db.users.get("u_1")!.stage).toBe("paused");
    await user.click(screen.getByRole("button", { name: "恢复匹配" }));
    expect(await screen.findByText("正在帮你匹配")).toBeInTheDocument();
    expect(db.users.get("u_1")!.stage).toBe("in_pool");
  });

  it("还没开始匹配时没有暂停按钮", async () => {
    renderApp("/settings", "new_user");
    expect(await screen.findByText("聊完、传好照片后就会开始匹配")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "暂停匹配" })).toBeNull();
  });

  it("退出登录后回到登录页，token 已清除并失效", async () => {
    const { user, router } = renderApp("/settings", "in_pool_waiting");
    await user.click(await screen.findByRole("button", { name: "退出登录" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(auth.get()).toBeNull();
    expect(db.tokens.has(MOCK_TOKEN)).toBe(false);
  });

  it("删除账号必须输入“删除”才能确认，成功后回到登录页且 token 已清除", async () => {
    const { user, router } = renderApp("/settings", "in_pool_waiting");
    const confirm = await screen.findByRole("button", { name: "确认删除账号" });
    expect(screen.getByText(/进行中的配对会取消/)).toBeInTheDocument();
    expect(confirm).toBeDisabled();
    const input = screen.getByLabelText(/请输入“删除”两个字/);
    await user.type(input, "删");
    expect(confirm).toBeDisabled();
    await user.type(input, "掉");
    expect(confirm).toBeDisabled();
    await user.clear(input);
    await user.type(input, "删除");
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(auth.get()).toBeNull();
    expect(db.users.has("u_1")).toBe(false);
  });
});
