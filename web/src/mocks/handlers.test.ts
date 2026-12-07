// 对假后端逐个接口发请求，核对返回的形状和接口约定的例子一致（每个接口至少一个成功、一个失败）。

import { beforeEach, describe, expect, it } from "vitest";
import { ApiError, auth, request } from "../api/client";
import type {
  LoginResponse,
  MatchCard,
  MatchesResponse,
  Me,
  MessagesResponse,
  Meta,
  Photo,
  PhotosResponse,
  ProfileView,
  StatusResponse,
} from "../api/types";
import { MOCK_TOKEN, db, nowMs, resetMockDb } from "./db";

const keys = (o: object) => Object.keys(o).sort();
const err = (p: Promise<unknown>) => p.then(() => null, (e: unknown) => e as ApiError);
const png = (bytes = 10) => new File([new Uint8Array(bytes)], "a.png", { type: "image/png" });
const form = (f: File) => {
  const fd = new FormData();
  fd.append("file", f);
  return fd;
};
const tomorrow = () => new Date(nowMs() + 8 * 3600_000 + 24 * 3600_000).toISOString().slice(0, 10);

beforeEach(() => auth.set(MOCK_TOKEN));

describe("登录", () => {
  it("获取验证码 204；一分钟内再要 429；手机号不对 422", async () => {
    auth.clear();
    await expect(request("POST", "/api/auth/code", { phone: "13900000001" })).resolves.toBeUndefined();
    expect((await err(request("POST", "/api/auth/code", { phone: "13900000001" })))?.code).toBe("too_many");
    expect((await err(request("POST", "/api/auth/code", { phone: "123" })))?.status).toBe(422);
  });

  it("登录返回 token 和 user_id；验证码错 422；新手机号建新用户", async () => {
    auth.clear();
    const r = await request<LoginResponse>("POST", "/api/auth/login", { phone: "13800000000", code: "000000" });
    expect(keys(r)).toEqual(["token", "user_id"]);
    expect(r.user_id).toBe("u_1");
    expect((await err(request("POST", "/api/auth/login", { phone: "13800000000", code: "111111" })))?.code)
      .toBe("invalid");
    const n = await request<LoginResponse>("POST", "/api/auth/login", { phone: "13912345678", code: "000000" });
    expect(n.user_id).not.toBe("u_1");
  });

  it("退出登录后 token 失效", async () => {
    await expect(request("POST", "/api/auth/logout")).resolves.toBeUndefined();
    expect((await err(request("GET", "/api/me")))?.status).toBe(401);
  });
});

describe("我", () => {
  it("GET /api/me 的形状；没带 token 401", async () => {
    const me = await request<Me>("GET", "/api/me");
    expect(keys(me)).toEqual(["nickname", "photo_count", "pool", "stage", "todo", "user_id"]);
    expect(me.todo).toEqual([{ kind: "chat" }, { kind: "photo" }]);
    auth.clear();
    expect((await err(request("GET", "/api/me")))?.code).toBe("unauthorized");
  });

  it("暂停、恢复返回 /api/me；还没入池时暂停 409", async () => {
    expect((await err(request("POST", "/api/me/pause")))?.status).toBe(409);
    resetMockDb("in_pool_waiting");
    expect((await request<Me>("POST", "/api/me/pause")).stage).toBe("paused");
    expect((await request<Me>("POST", "/api/me/resume")).stage).toBe("in_pool");
  });

  it("删除账号 204，之后 token 失效", async () => {
    await expect(request("DELETE", "/api/me")).resolves.toBeUndefined();
    expect((await err(request("GET", "/api/me")))?.status).toBe(401);
  });

  it("停用的用户只能看 /api/me，其余 403", async () => {
    db.users.get("u_1")!.stage = "blocked";
    expect((await request<Me>("GET", "/api/me")).stage).toBe("blocked");
    expect((await err(request("GET", "/api/chat")))?.code).toBe("blocked");
  });
});

describe("聊天", () => {
  it("新用户第一次就有开场白；发送返回自己这条和 agent 的回复；after 只给之后的", async () => {
    const first = await request<MessagesResponse>("GET", "/api/chat");
    expect(first.messages.map((m) => m.role)).toEqual(["agent"]);
    expect(keys(first.messages[0]!)).toEqual(["created_at", "role", "seq", "text"]);
    expect(first.messages[0]!.created_at).toMatch(/\+08:00$/);
    const sent = await request<MessagesResponse>("POST", "/api/chat", { text: "我叫小林" });
    expect(sent.messages.map((m) => m.role)).toEqual(["user", "agent"]);
    const after = await request<MessagesResponse>("GET", `/api/chat?after=${first.messages[0]!.seq}`);
    expect(after.messages.map((m) => m.seq)).toEqual(sent.messages.map((m) => m.seq));
  });

  it("空白、超过 2000 字 422；缺字段 400", async () => {
    expect((await err(request("POST", "/api/chat", { text: "   " })))?.status).toBe(422);
    expect((await err(request("POST", "/api/chat", { text: "长".repeat(2001) })))?.status).toBe(422);
    expect((await err(request("POST", "/api/chat", { txt: "x" })))?.status).toBe(400);
  });
});

describe("照片", () => {
  it("上传返回 {id, url}；第 4 张 422；不是图片 422；删除 204，再删 404", async () => {
    const p = await request<Photo>("POST", "/api/photos", form(png()));
    expect(keys(p)).toEqual(["id", "url"]);
    expect(p.url).toMatch(new RegExp(`^/api/photo/${p.id}\\?exp=\\d+&sig=`));
    await request("POST", "/api/photos", form(png()));
    await request("POST", "/api/photos", form(png()));
    expect((await err(request("POST", "/api/photos", form(png()))))?.code).toBe("invalid");
    const pdf = new File(["%PDF"], "a.pdf", { type: "application/pdf" });
    expect((await err(request("POST", "/api/photos", form(pdf))))?.status).toBe(422);
    const list = await request<PhotosResponse>("GET", "/api/photos");
    expect(list.photos).toHaveLength(3);
    await expect(request("DELETE", `/api/photos/${p.id}`)).resolves.toBeUndefined();
    expect((await err(request("DELETE", `/api/photos/${p.id}`)))?.status).toBe(404);
  });

  it("签名链接不需要登录就能取到图片；没有签名 404", async () => {
    const p = await request<Photo>("POST", "/api/photos", form(png(20)));
    auth.clear();
    const ok = await fetch(new URL(p.url, location.href));
    expect(ok.status).toBe(200);
    expect(ok.headers.get("content-type")).toBe("image/png");
    const bad = await fetch(new URL(`/api/photo/${p.id}`, location.href));
    expect(bad.status).toBe(404);
  });
});

describe("档案", () => {
  it("GET /api/profile 的形状和约定一致", async () => {
    resetMockDb("in_pool_waiting");
    const p = await request<ProfileView>("GET", "/api/profile");
    expect(keys(p)).toEqual(["custom_checks", "extra_facts", "facts", "preferences", "rules", "texts"]);
    expect(keys(p.facts[0]!)).toEqual(["confirmed", "field", "label", "status", "text", "visibility"]);
    expect(keys(p.extra_facts[0]!)).toEqual(["confirmed", "text", "topic", "visibility"]);
    expect(keys(p.preferences[0]!)).toEqual(["confirmed", "id", "strength", "text"]);
    expect(keys(p.texts)).toEqual(["ideal_partner", "self_description"]);
    auth.clear();
    expect((await err(request("GET", "/api/profile")))?.status).toBe(401);
  });
});

describe("配对", () => {
  it("列表和卡片的形状和约定一致；别人的配对 404", async () => {
    resetMockDb("deciding");
    const list = await request<MatchesResponse>("GET", "/api/matches");
    expect(keys(list.matches[0]!)).toEqual(["deadline", "match_id", "other_nickname", "result_text", "status"]);
    expect(list.matches[0]!.status).toBe("deciding");
    const card = await request<MatchCard>("GET", "/api/matches/m_7");
    expect(keys(card)).toEqual(["deadline", "match_id", "match_points", "other", "plan", "result_text", "status",
      "summary", "transcript", "uncertain", "wechat"]);
    expect(keys(card.other)).toEqual(["nickname", "photos"]);
    expect(card.wechat).toBeNull();
    expect((await err(request("GET", "/api/matches/m_nope")))?.code).toBe("not_found");
  });

  it("deciding 场景里提交 yes 后状态变成 waiting_other，再提交 no 返回 409", async () => {
    resetMockDb("deciding");
    const r = await request<StatusResponse>("POST", "/api/matches/m_7/decision", { decision: "yes" });
    expect(r).toEqual({ status: "waiting_other" });
    expect(await request<StatusResponse>("POST", "/api/matches/m_7/decision", { decision: "yes" }))
      .toEqual({ status: "waiting_other" });                                     // 重复提交相同的决定
    expect((await err(request("POST", "/api/matches/m_7/decision", { decision: "no" })))?.code).toBe("not_your_turn");
    expect((await err(request("POST", "/api/matches/m_7/decision", { decision: "maybe" })))?.status).toBe(400);
  });

  it("填空闲时间：合法 → waiting_availability；微信号不合法 422；状态不对 409", async () => {
    resetMockDb("both_yes");
    const body = { slots: [{ date: tomorrow(), period: "evening" }], districts: ["徐汇"], wechat_id: "x" };
    expect((await err(request("POST", "/api/matches/m_7/availability", body)))?.status).toBe(422);
    const ok = await request<StatusResponse>("POST", "/api/matches/m_7/availability", { ...body, wechat_id: "lin_2026" });
    expect(ok.status).toBe("waiting_availability");
    expect((await err(request("POST", "/api/matches/m_7/availability", { ...body, wechat_id: "lin_2026" })))?.status)
      .toBe(409);
  });

  it("确认方案：accept → waiting_plan；不在 confirm_plan 时 409", async () => {
    resetMockDb("confirm_plan");
    expect((await request<MatchCard>("GET", "/api/matches/m_7")).plan).toMatchObject({ self_arranged: false });
    expect((await request<StatusResponse>("POST", "/api/matches/m_7/plan", { accept: true })).status)
      .toBe("waiting_plan");
    expect((await err(request("POST", "/api/matches/m_7/plan", { accept: true })))?.status).toBe(409);
  });

  it("arranged 的卡片带微信号", async () => {
    resetMockDb("arranged");
    expect((await request<MatchCard>("GET", "/api/matches/m_7")).wechat).toBe("azhe_2026");
  });

  it("反馈：没见成只带 met；见了要带后两项；状态不对 409", async () => {
    resetMockDb("feedback");
    expect((await err(request("POST", "/api/matches/m_7/feedback", { met: "no", meet_again: true })))?.status).toBe(422);
    expect((await err(request("POST", "/api/matches/m_7/feedback", { met: "yes" })))?.status).toBe(400);
    expect((await request<StatusResponse>("POST", "/api/matches/m_7/feedback", { met: "no" })).status).toBe("arranged");
    expect((await err(request("POST", "/api/matches/m_7/feedback", { met: "no" })))?.status).toBe(409);
  });

  it("ended 的卡片没有照片、总结和对话，只有一句结果", async () => {
    resetMockDb("ended");
    const card = await request<MatchCard>("GET", "/api/matches/m_7");
    expect(card.other.photos).toEqual([]);
    expect(card.summary).toBeNull();
    expect(card.transcript).toEqual([]);
    expect(card.result_text).toBe("这次没有匹配成功");
  });
});

describe("其他", () => {
  it("GET /api/meta 不需要登录，有 16 个区、三个时段", async () => {
    auth.clear();
    const meta = await request<Meta>("GET", "/api/meta");
    expect(meta.districts).toHaveLength(16);
    expect(meta.periods.map((p) => p.key)).toEqual(["morning", "afternoon", "evening"]);
    expect(meta.max_photos).toBe(3);
  });

  it("约定以外的地址 404", async () => {
    expect((await err(request("GET", "/api/nope")))?.code).toBe("not_found");
  });
});
