import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { auth } from "../api/client";
import { server } from "../mocks/server";
import { renderApp } from "../test/render";

describe("登录页", () => {
  it("手机号不合法时不能获取验证码；合法时请求一次并开始 60 秒倒数", async () => {
    let calls = 0;
    server.use(http.post("/api/auth/code", () => {
      calls += 1;
      return new HttpResponse(null, { status: 204 });
    }));
    const { user } = renderApp("/login", "new_user", { loggedIn: false });
    const phone = await screen.findByLabelText("手机号");
    const get = screen.getByRole("button", { name: "获取验证码" });
    expect(get).toBeDisabled();
    await user.type(phone, "2380000000a1");                  // 字母被去掉；不是 1 开头
    expect(phone).toHaveValue("23800000001");
    expect(get).toBeDisabled();
    await user.clear(phone);
    await user.type(phone, "13800000000");
    expect(get).toBeEnabled();
    await user.click(get);
    expect(await screen.findByRole("button", { name: /60 秒后可以重新获取/ })).toBeDisabled();
    expect(calls).toBe(1);
    expect(screen.getByLabelText("验证码")).toBeInTheDocument();
  });

  it("验证码错误时显示提示并留在登录页", async () => {
    const { user, router } = renderApp("/login", "new_user", { loggedIn: false });
    await user.type(await screen.findByLabelText("手机号"), "13800000000");
    await user.click(screen.getByRole("button", { name: "获取验证码" }));
    await user.type(await screen.findByLabelText("验证码"), "123456");
    await user.click(screen.getByRole("button", { name: "登录" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("验证码不对");
    expect(router.state.location.pathname).toBe("/login");
    expect(auth.get()).toBeNull();
  });

  it("登录成功后进入首页，token 已保存", async () => {
    const { user, router } = renderApp("/login", "new_user", { loggedIn: false });
    await user.type(await screen.findByLabelText("手机号"), "13800000000");
    await user.click(screen.getByRole("button", { name: "获取验证码" }));
    await user.type(await screen.findByLabelText("验证码"), "000000");
    await user.click(screen.getByRole("button", { name: "登录" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(auth.get()).toBeTruthy();
    expect(await screen.findByText("我有个问题想问你")).toBeInTheDocument();
  });

  it("页面下方说明会收集哪些信息、哪些会给对方看", async () => {
    renderApp("/login", "new_user", { loggedIn: false });
    expect(await screen.findByText(/择偶要求.*不会给对方看/)).toBeInTheDocument();
  });
});
