import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { auth } from "./api/client";
import { keys } from "./api/hooks";
import { db } from "./mocks/db";
import { renderApp } from "./test/render";

describe("路由守卫和外壳", () => {
  it("没登录访问 /matches 会去登录页，登录后回到 /matches", async () => {
    const { user, router, client } = renderApp("/matches", "deciding", { loggedIn: false });
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(router.state.location.search).toBe("?next=%2Fmatches");
    await user.type(await screen.findByLabelText("手机号"), "13800000000");
    await user.click(screen.getByRole("button", { name: "获取验证码" }));
    await user.type(await screen.findByLabelText("验证码"), "000000");
    await user.click(screen.getByRole("button", { name: "登录" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/matches"));
    await waitFor(() => expect(client.isFetching()).toBe(0));   // 别把没回来的请求留给下一个测试
  });

  it("任何接口返回 401 都回到登录页", async () => {
    const { router, client } = renderApp("/", "deciding");
    await screen.findByText("有一位可能合适的人，来看看吧");
    db.tokens.clear();                                         // token 在后端失效了
    await client.invalidateQueries({ queryKey: keys.me });
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(router.state.location.search).toBe("?next=%2F");
    expect(auth.get()).toBeNull();
  });

  it("blocked 的用户看不到底部标签，也去不了别的页面", async () => {
    const { router } = renderApp("/matches", "in_pool_waiting", { setup: () => { db.users.get("u_1")!.stage = "blocked"; } });
    expect(await screen.findByText("你的账号已停用，暂时不能继续使用。")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/");
    expect(screen.queryByRole("navigation", { name: "主导航" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("聊天或配对有待办时，对应的标签有红点", async () => {
    renderApp("/", "new_user");
    const nav = await screen.findByRole("navigation", { name: "主导航" });
    await waitFor(() => expect(within(nav).getByRole("link", { name: /聊天/ })).toContainElement(
      within(nav).getByLabelText("有待办")));
    expect(within(nav).getByRole("link", { name: /配对/ })).not.toContainElement(within(nav).getByLabelText("有待办"));
  });

  it("配对有待办时配对标签有红点", async () => {
    renderApp("/", "deciding");
    const nav = await screen.findByRole("navigation", { name: "主导航" });
    await waitFor(() => expect(within(within(nav).getByRole("link", { name: /配对/ })).getByLabelText("有待办"))
      .toBeInTheDocument());
    expect(within(within(nav).getByRole("link", { name: /聊天/ })).queryByLabelText("有待办")).toBeNull();
  });
});
