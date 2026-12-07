import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { server } from "../mocks/server";
import { ApiError, auth, request } from "./client";

describe("request", () => {
  it("带上 token，并把错误响应变成 ApiError", async () => {
    let seen: string | null = null;
    server.use(http.post("/api/x", ({ request: r }) => {
      seen = r.headers.get("authorization");
      return HttpResponse.json({ error: { code: "not_your_turn", message: "现在不能做这个操作" } }, { status: 409 });
    }));
    auth.set("t1");
    const e = await request("POST", "/api/x", { a: 1 }).catch((x: unknown) => x);
    expect(seen).toBe("Bearer t1");
    expect(e).toBeInstanceOf(ApiError);
    expect((e as ApiError).status).toBe(409);
    expect((e as ApiError).code).toBe("not_your_turn");
    expect((e as ApiError).message).toBe("现在不能做这个操作");
  });

  it("401 时清掉 token 并调用 onUnauthorized 的回调", async () => {
    server.use(http.get("/api/x", () => HttpResponse.json({ error: { code: "unauthorized", message: "请先登录" } },
      { status: 401 })));
    auth.set("t1");
    const cb = vi.fn();
    const off = auth.onUnauthorized(cb);
    await expect(request("GET", "/api/x")).rejects.toMatchObject({ status: 401, code: "unauthorized" });
    expect(auth.get()).toBeNull();
    expect(cb).toHaveBeenCalledTimes(1);
    off();
  });

  it("旧 token 的请求迟到返回 401 时，不清掉新登录的 token", async () => {
    let release!: () => void;
    server.use(http.get("/api/slow", async () => {
      await new Promise<void>((r) => { release = r; });
      return HttpResponse.json({ error: { code: "unauthorized", message: "请先登录" } }, { status: 401 });
    }));
    auth.set("old");
    const cb = vi.fn();
    const off = auth.onUnauthorized(cb);
    const pending = request("GET", "/api/slow").catch((e: unknown) => e);
    await vi.waitFor(() => expect(release).toBeTypeOf("function"));
    auth.set("new");                                   // 这期间重新登录了
    release();
    expect(await pending).toMatchObject({ status: 401 });
    expect(auth.get()).toBe("new");
    expect(cb).not.toHaveBeenCalled();
    off();
  });

  it("204 返回 undefined；网络失败时抛出 code 为 network 的 ApiError", async () => {
    server.use(
      http.post("/api/ok", () => new HttpResponse(null, { status: 204 })),
      http.get("/api/down", () => HttpResponse.error()),
    );
    await expect(request("POST", "/api/ok")).resolves.toBeUndefined();
    await expect(request("GET", "/api/down")).rejects.toMatchObject({ status: 0, code: "network" });
  });

  it("没有 JSON 错误体时也给出可读的说明", async () => {
    server.use(http.get("/api/boom", () => new HttpResponse("oops", { status: 500 })));
    await expect(request("GET", "/api/boom")).rejects.toMatchObject({ status: 500, code: "server" });
  });

  it("FormData 原样发送，不设 JSON 头", async () => {
    let type: string | null = "";
    server.use(http.post("/api/up", ({ request: r }) => {
      type = r.headers.get("content-type");
      return HttpResponse.json({ ok: true });
    }));
    const form = new FormData();
    form.append("file", new File(["x"], "a.png", { type: "image/png" }));
    await request("POST", "/api/up", form);
    expect(type).toMatch(/^multipart\/form-data/);
  });
});
