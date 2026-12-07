// 按接口约定写的假后端（MSW）。每个接口都有：成功的返回、没带 token 的 401、状态不对的 409、内容不合法的 422 等。

import { http, HttpResponse, type HttpResponseResolver } from "msw";
import type {
  AvailabilityRequest,
  DecisionRequest,
  FeedbackRequest,
  MatchStatus,
  MatchSummary,
  Me,
  Todo,
} from "../api/types";
import {
  CHAT_DONE_REPLY,
  CHAT_SCRIPT,
  DISTRICTS,
  ENDED_TEXT,
  GREETING,
  MAX_BYTES,
  MAX_PHOTOS,
  MOCK_CODE,
  type MockMatch,
  type MockUser,
  addUser,
  chatMessage,
  currentUser,
  db,
  endedOverrides,
  isoShanghai,
  nextId,
  nowMs,
  photoUrl,
  proposedPlan,
} from "./db";

const HOUR = 3600_000;

// ---------------------------------------------------------------- 小工具

function fail(status: number, code: string, message: string) {
  return HttpResponse.json({ error: { code, message } }, { status });
}

const unauthorized = () => fail(401, "unauthorized", "请先登录");
const notFound = () => fail(404, "not_found", "没有找到");
const notYourTurn = () => fail(409, "not_your_turn", "现在不能做这个操作");
const badRequest = () => fail(400, "bad_request", "参数格式不对");
const invalid = (message: string) => fail(422, "invalid", message);

function tokenOf(request: Request): string | null {
  const h = request.headers.get("authorization") ?? "";
  const [scheme, token] = h.split(" ");
  return scheme?.toLowerCase() === "bearer" && token ? token : null;
}

type Authed = { user: MockUser; token: string };

/** 包一层登录检查；allowBlocked 只给 GET /api/me 用。 */
function authed(fn: (ctx: Authed, info: Parameters<HttpResponseResolver>[0]) => Response | Promise<Response>,
  { allowBlocked = false } = {}): HttpResponseResolver {
  return async (info) => {
    const key = `${info.request.method} ${new URL(info.request.url).pathname}`;
    for (const [prefix, n] of db.failNext) {
      if (n > 0 && key.startsWith(prefix)) {
        db.failNext.set(prefix, n - 1);
        return HttpResponse.error();
      }
    }
    const token = tokenOf(info.request);
    const user = currentUser(token);
    if (!token || !user) return unauthorized();
    if (user.stage === "blocked" && !allowBlocked) return fail(403, "blocked", "账号已停用");
    return fn({ user, token }, info);
  };
}

async function jsonBody<T>(request: Request): Promise<T | null> {
  try {
    const body: unknown = await request.json();
    return body && typeof body === "object" ? (body as T) : null;
  } catch {
    return null;
  }
}

const TODO_ORDER: Record<string, number> = { decide: 0, confirm_plan: 1, availability: 2, feedback: 3 };
const TODO_BY_STATUS: Partial<Record<MatchStatus, Todo["kind"]>> = {
  deciding: "decide",
  confirm_plan: "confirm_plan",
  availability: "availability",
  feedback: "feedback",
};

function meOf(user: MockUser): Me {
  const todo: Todo[] = [];
  for (const m of [...db.matches.values()].sort((a, b) => a.createdAt - b.createdAt)) {
    const kind = TODO_BY_STATUS[m.card.status];
    if (kind) todo.push({ kind, match_id: m.card.match_id } as Todo);
  }
  todo.sort((a, b) => (TODO_ORDER[a.kind] ?? 9) - (TODO_ORDER[b.kind] ?? 9));
  if (user.chatPending) todo.push({ kind: "chat" });
  if (user.photos.length < 1) todo.push({ kind: "photo" });
  return {
    user_id: user.id,
    nickname: user.nickname,
    stage: user.stage,
    photo_count: user.photos.length,
    pool: user.pool,
    todo,
  };
}

/** 聊完脚本、有照片之后入池。 */
function maybeEnterPool(user: MockUser): void {
  if (user.stage === "onboarding" && user.scriptStep >= CHAT_SCRIPT.length && user.photos.length > 0) {
    user.stage = "in_pool";
    user.pool = "waiting";
    user.chatPending = false;
    user.messages.push(chatMessage("agent", "资料都齐了！现在报名的人还不够多，匹配开始时会第一时间通知你。"));
  }
}

function summaryOf(m: MockMatch): MatchSummary {
  return {
    match_id: m.card.match_id,
    status: m.card.status,
    other_nickname: m.card.other.nickname,
    deadline: m.card.deadline,
    result_text: m.card.result_text,
  };
}

function freshCard(m: MockMatch) {
  // 照片链接每次取卡片时重新签名
  const photos = m.card.status === "ended" ? [] : ["p_other1", "p_other2"].map(photoUrl);
  return { ...m.card, other: { ...m.card.other, photos } };
}

function matchOr404(id: string | readonly string[] | undefined): MockMatch | undefined {
  return typeof id === "string" ? db.matches.get(id) : undefined;
}

const WECHAT = /^[A-Za-z][A-Za-z0-9_-]{5,19}$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const PERIODS = new Set(["morning", "afternoon", "evening"]);

function todayShanghai(): string {
  return new Date(nowMs() + 8 * HOUR).toISOString().slice(0, 10);
}

function plusDays(day: string, n: number): string {
  const [y, m, d] = day.split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

function availabilityProblems(body: AvailabilityRequest): string[] {
  const problems: string[] = [];
  const today = todayShanghai();
  const last = plusDays(today, 14);
  if (!body.slots.length) problems.push("至少选一个时间段");
  for (const s of body.slots) {
    if (!(s.date > today && s.date <= last)) problems.push(`${s.date} 不在明天到 14 天后之间`);
  }
  if (!body.districts.length) problems.push("至少选一个区");
  for (const d of body.districts) if (!DISTRICTS.includes(d)) problems.push(`${d} 不是上海的区`);
  if (!WECHAT.test(body.wechat_id)) problems.push("微信号需要 6 到 20 位，以字母开头，只含字母、数字、下划线和减号");
  return problems;
}

function isAvailabilityBody(b: unknown): b is AvailabilityRequest {
  const x = b as AvailabilityRequest;
  return !!x && Array.isArray(x.slots) && Array.isArray(x.districts) && typeof x.wechat_id === "string"
    && x.slots.every((s) => s && typeof s.date === "string" && DATE.test(s.date) && PERIODS.has(s.period))
    && x.districts.every((d) => typeof d === "string");
}

// ---------------------------------------------------------------- 接口

export const handlers = [
  // ------------------------------------------------------------ 登录
  http.post("/api/auth/code", async ({ request }) => {
    const body = await jsonBody<{ phone?: unknown }>(request);
    if (!body || typeof body.phone !== "string") return badRequest();
    if (!/^1\d{10}$/.test(body.phone)) return invalid("手机号格式不对");
    const last = db.codeRequests.get(body.phone);
    if (last !== undefined && nowMs() - last < 60_000) return fail(429, "too_many", "请一分钟后再获取验证码");
    db.codeRequests.set(body.phone, nowMs());
    return new HttpResponse(null, { status: 204 });
  }),

  http.post("/api/auth/login", async ({ request }) => {
    const body = await jsonBody<{ phone?: unknown; code?: unknown }>(request);
    if (!body || typeof body.phone !== "string" || typeof body.code !== "string") return badRequest();
    if (!/^1\d{10}$/.test(body.phone)) return invalid("手机号格式不对");
    const fails = (db.loginFailures.get(body.phone) ?? []).filter((t) => nowMs() - t < HOUR);
    if (fails.length >= 5) return fail(429, "too_many", "尝试次数太多，请一小时后再试");
    if (body.code !== MOCK_CODE) {
      db.loginFailures.set(body.phone, [...fails, nowMs()]);
      return invalid("验证码不对");
    }
    let user = [...db.users.values()].find((u) => u.phone === body.phone);
    if (!user) {
      user = addUser(nextId("u"), body.phone);
      user.messages.push(chatMessage("agent", GREETING));
    }
    const token = nextId("tok");
    db.tokens.set(token, user.id);
    return HttpResponse.json({ token, user_id: user.id });
  }),

  http.post("/api/auth/logout", authed(({ token }) => {
    db.tokens.delete(token);
    return new HttpResponse(null, { status: 204 });
  }, { allowBlocked: true })),

  // ------------------------------------------------------------ 我
  http.get("/api/me", authed(({ user }) => HttpResponse.json(meOf(user)), { allowBlocked: true })),

  http.post("/api/me/pause", authed(({ user }) => {
    if (user.stage === "in_pool") user.stage = "paused";
    else if (user.stage !== "paused") return notYourTurn();
    return HttpResponse.json(meOf(user));
  })),

  http.post("/api/me/resume", authed(({ user }) => {
    if (user.stage === "paused") user.stage = "in_pool";
    else if (user.stage !== "in_pool") return notYourTurn();
    return HttpResponse.json(meOf(user));
  })),

  http.delete("/api/me", authed(({ user }) => {
    db.users.delete(user.id);
    for (const [t, uid] of db.tokens) if (uid === user.id) db.tokens.delete(t);
    db.matches.clear();
    return new HttpResponse(null, { status: 204 });
  })),

  // ------------------------------------------------------------ 聊天
  http.get("/api/chat", authed(({ user }, { request }) => {
    const raw = new URL(request.url).searchParams.get("after");
    if (raw !== null && !/^\d+$/.test(raw)) return badRequest();
    const after = raw === null ? null : Number(raw);
    return HttpResponse.json({ messages: user.messages.filter((m) => after === null || m.seq > after) });
  })),

  http.post("/api/chat", authed(async ({ user }, { request }) => {
    const body = await jsonBody<{ text?: unknown }>(request);
    if (!body || typeof body.text !== "string") return badRequest();
    const text = body.text.trim();
    if (!text) return invalid("消息不能为空");
    if (text.length > 2000) return invalid("一条消息最多 2000 字");
    const mine = chatMessage("user", text);
    const reply = chatMessage("agent", user.scriptStep < CHAT_SCRIPT.length ? CHAT_SCRIPT[user.scriptStep]! : CHAT_DONE_REPLY);
    if (user.scriptStep === 0) user.nickname = text.slice(0, 10);
    user.scriptStep += 1;
    user.messages.push(mine, reply);
    const added = [mine, reply];
    const before = user.messages.length;
    maybeEnterPool(user);
    added.push(...user.messages.slice(before));
    return HttpResponse.json({ messages: added });
  })),

  // ------------------------------------------------------------ 照片
  http.get("/api/photos", authed(({ user }) =>
    HttpResponse.json({ photos: user.photos.map((p) => ({ id: p.id, url: photoUrl(p.id) })) }))),

  http.post("/api/photos", authed(async ({ user }, { request }) => {
    let file: FormDataEntryValue | null = null;
    try {
      file = (await request.formData()).get("file");
    } catch {
      return badRequest();
    }
    if (!file || typeof file === "string") return badRequest();
    if (!["image/jpeg", "image/png"].includes(file.type)) return invalid("只支持 JPEG 和 PNG 照片");
    if (file.size > MAX_BYTES) return invalid("照片不能超过 8 MB");
    if (user.photos.length >= MAX_PHOTOS) return invalid(`最多上传 ${MAX_PHOTOS} 张照片`);
    const photo = { id: nextId("p"), bytes: new Uint8Array(await file.arrayBuffer()), type: file.type };
    user.photos.push(photo);
    maybeEnterPool(user);
    return HttpResponse.json({ id: photo.id, url: photoUrl(photo.id) });
  })),

  http.delete("/api/photos/:id", authed(({ user }, { params }) => {
    const i = user.photos.findIndex((p) => p.id === params.id);
    if (i < 0) return notFound();
    user.photos.splice(i, 1);
    return new HttpResponse(null, { status: 204 });
  })),

  http.get("/api/photo/:id", ({ params, request }) => {
    const url = new URL(request.url);
    const exp = Number(url.searchParams.get("exp"));
    if (!url.searchParams.get("sig") || !(exp * 1000 > nowMs())) return notFound();
    const id = String(params.id);
    const photo = db.otherPhotos.get(id) ?? [...db.users.values()].flatMap((u) => u.photos).find((p) => p.id === id);
    if (!photo) return notFound();
    return new HttpResponse(photo.bytes.slice().buffer, { headers: { "Content-Type": photo.type } });
  }),

  // ------------------------------------------------------------ 档案
  http.get("/api/profile", authed(({ user }) => HttpResponse.json(user.profile))),

  // ------------------------------------------------------------ 配对
  http.get("/api/matches", authed(() => {
    const list = [...db.matches.values()].sort((a, b) => b.createdAt - a.createdAt).map(summaryOf);
    return HttpResponse.json({ matches: list });
  })),

  http.get("/api/matches/:id", authed((_ctx, { params }) => {
    const m = matchOr404(params.id);
    return m ? HttpResponse.json(freshCard(m)) : notFound();
  })),

  http.post("/api/matches/:id/decision", authed(async (_ctx, { params, request }) => {
    const m = matchOr404(params.id);
    if (!m) return notFound();
    const body = await jsonBody<DecisionRequest>(request);
    if (!body || (body.decision !== "yes" && body.decision !== "no")) return badRequest();
    m.lastBody = body;
    if (m.decision === body.decision) return HttpResponse.json({ status: m.card.status });   // 重复提交相同的决定
    if (m.card.status !== "deciding") return notYourTurn();
    m.decision = body.decision;
    m.card = { ...m.card, status: "waiting_other", deadline: null };
    return HttpResponse.json({ status: m.card.status });
  })),

  http.post("/api/matches/:id/availability", authed(async (_ctx, { params, request }) => {
    const m = matchOr404(params.id);
    if (!m) return notFound();
    const body = await jsonBody<unknown>(request);
    if (!isAvailabilityBody(body)) return badRequest();
    m.lastBody = body;
    if (m.card.status !== "availability") return notYourTurn();
    const problems = availabilityProblems(body);
    if (problems.length) return invalid(problems.join("；"));
    m.lastAvailability = body;
    m.card = { ...m.card, status: "waiting_availability" };
    return HttpResponse.json({ status: m.card.status });
  })),

  http.post("/api/matches/:id/plan", authed(async (_ctx, { params, request }) => {
    const m = matchOr404(params.id);
    if (!m) return notFound();
    const body = await jsonBody<{ accept?: unknown }>(request);
    if (!body || typeof body.accept !== "boolean") return badRequest();
    m.lastBody = body;
    if (m.card.status !== "confirm_plan") return notYourTurn();
    if (body.accept) {
      m.card = { ...m.card, status: "waiting_plan" };
    } else if (m.scheduleRound === 1) {
      m.scheduleRound = 2;
      m.card = { ...m.card, status: "availability", plan: null, deadline: isoShanghai(nowMs() + 48 * HOUR) };
    } else {
      m.card = { ...m.card, status: "arranged", plan: { date: null, period: null, district: null, self_arranged: true },
        wechat: "azhe_2026", deadline: null };
    }
    return HttpResponse.json({ status: m.card.status });
  })),

  http.post("/api/matches/:id/feedback", authed(async (_ctx, { params, request }) => {
    const m = matchOr404(params.id);
    if (!m) return notFound();
    const body = await jsonBody<FeedbackRequest & Record<string, unknown>>(request);
    if (!body || !["yes", "rescheduled", "no"].includes(String(body.met))) return badRequest();
    m.lastBody = body;
    if (m.card.status !== "feedback") return notYourTurn();
    if (body.met === "yes" && (typeof body.meet_again !== "boolean" || typeof body.as_described !== "boolean")) {
      return badRequest();
    }
    if (body.met !== "yes" && ("meet_again" in body || "as_described" in body)) {
      return invalid("没有见面时不用回答后两个问题");
    }
    if (body.met === "rescheduled") {
      if (typeof body.new_date !== "string" || !DATE.test(body.new_date) || body.new_date <= todayShanghai()) {
        return invalid("改期需要给出今天之后的新日期");
      }
      m.card = { ...m.card, status: "arranged", plan: m.card.plan && { ...m.card.plan, date: body.new_date } };
    } else {
      m.card = { ...m.card, status: "arranged" };          // 等对方也反馈
    }
    m.lastFeedback = body;
    return HttpResponse.json({ status: m.card.status });
  })),

  // ------------------------------------------------------------ 其他
  http.get("/api/meta", () =>
    HttpResponse.json({
      districts: DISTRICTS,
      periods: [
        { key: "morning", label: "上午" },
        { key: "afternoon", label: "下午" },
        { key: "evening", label: "晚上" },
      ],
      max_photos: MAX_PHOTOS,
    })),

  // 约定以外的 /api 地址
  http.all("/api/*", () => notFound()),
];

/** 测试用：另一方也做了决定、方案出来了等（模拟后台推进）。 */
export const mockFlow = {
  otherSaysYes(id: string) {
    const m = db.matches.get(id);
    if (m && m.card.status === "waiting_other" && m.decision === "yes") {
      m.card = { ...m.card, status: "availability", deadline: isoShanghai(nowMs() + 48 * HOUR) };
    } else if (m && m.card.status === "waiting_other") {
      m.card = { ...m.card, status: "ended", ...endedOverrides(ENDED_TEXT) };
    }
  },
  /** 对方也填好了空闲时间，系统给出了方案。 */
  availabilityMatched(id: string) {
    const m = db.matches.get(id);
    if (m && m.card.status === "waiting_availability") {
      m.card = { ...m.card, status: "confirm_plan", plan: proposedPlan(), deadline: isoShanghai(nowMs() + 24 * HOUR) };
    }
  },
  /** 对方也确认了方案。 */
  planAgreed(id: string) {
    const m = db.matches.get(id);
    if (m && m.card.status === "waiting_plan") {
      m.card = { ...m.card, status: "arranged", wechat: "azhe_2026", deadline: null };
    }
  },
  planProposed(id: string) {
    const m = db.matches.get(id);
    if (m) m.card = { ...m.card, status: "confirm_plan", plan: proposedPlan(), deadline: isoShanghai(nowMs() + 24 * HOUR) };
  },
};
