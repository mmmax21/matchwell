// 假后端的内存状态和预设场景。按接口约定的形状存数据，handlers.ts 只负责把它们按接口返回。
// 开发服务器（npm run dev）和测试共用。

import type {
  MatchCard,
  MatchStatus,
  Message,
  Plan,
  ProfileView,
  Stage,
  PoolState,
  Slot,
  FeedbackRequest,
} from "../api/types";

export const SCENARIOS = [
  "new_user",
  "in_pool_waiting",
  "deciding",
  "both_yes",
  "confirm_plan",
  "arranged",
  "feedback",
  "ended",
] as const;
export type Scenario = (typeof SCENARIOS)[number];

export const MOCK_TOKEN = "mock-token";
export const MOCK_PHONE = "13800000000";
export const MOCK_CODE = "000000";
export const MAX_PHOTOS = 3;
export const MAX_BYTES = 8 * 1024 * 1024;
export const DISTRICTS = ["黄浦", "徐汇", "长宁", "静安", "普陀", "虹口", "杨浦", "闵行", "宝山", "嘉定", "浦东", "金山", "松江",
  "青浦", "奉贤", "崇明"];

export const GREETING =
  "你好呀！我是你的专属助手，接下来我会通过聊天了解你，帮你留意合适的人。\n先说说，我该怎么称呼你？";

/** 新用户聊天的固定脚本：前几条按顺序回复，之后回"好的，我记下了"。 */
export const CHAT_SCRIPT = [
  "好的，记下了。你是哪一年出生的？身高多少？",
  "收到。平时做什么工作，住在上海哪个区？",
  "明白了。你对另一半有什么特别在意的吗？比如年龄、身高、生活习惯……",
  "好的，我都记下了。最后传一张自己的照片吧，配对时对方最先看到的就是照片。",
];
export const CHAT_DONE_REPLY = "好的，我记下了。";

export type StoredPhoto = { id: string; bytes: Uint8Array; type: string };

export type MockMatch = {
  card: MatchCard;
  createdAt: number;
  scheduleRound: number;
  lastAvailability: { slots: Slot[]; districts: string[]; wechat_id: string } | null;
  lastFeedback: FeedbackRequest | null;
  decision: "yes" | "no" | null;
  /** 网页发过来的最后一个请求体（测试用来核对）。 */
  lastBody: unknown;
};

export type MockUser = {
  id: string;
  phone: string;
  nickname: string | null;
  stage: Stage;
  pool: PoolState;
  messages: Message[];
  scriptStep: number;
  photos: StoredPhoto[];
  profile: ProfileView;
  /** agent 有问题在等回答（todo 里的 chat）。 */
  chatPending: boolean;
};

export type MockDb = {
  users: Map<string, MockUser>;
  tokens: Map<string, string>; // token → user id
  matches: Map<string, MockMatch>;
  otherPhotos: Map<string, StoredPhoto>;
  codeRequests: Map<string, number>; // 手机号 → 上次请求验证码的时间
  loginFailures: Map<string, number[]>;
  seq: number;
  /** 下一个请求故意失败的次数（测试网络出错用）：按 "方法 路径前缀" 记。 */
  failNext: Map<string, number>;
};

export const db: MockDb = {
  users: new Map(),
  tokens: new Map(),
  matches: new Map(),
  otherPhotos: new Map(),
  codeRequests: new Map(),
  loginFailures: new Map(),
  seq: 1,
  failNext: new Map(),
};

// ---------------------------------------------------------------- 小工具

const HOUR = 3600_000;

export function nowMs(): number {
  return Date.now();
}

/** 带 +08:00 的 ISO 时间。 */
export function isoShanghai(ms: number): string {
  const d = new Date(ms + 8 * HOUR);
  return d.toISOString().replace(/\.\d{3}Z$/, "+08:00");
}

export function nextId(prefix: string): string {
  db.seq += 1;
  return `${prefix}_${db.seq}`;
}

function svgPhoto(label: string, hue: number): StoredPhoto {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800" viewBox="0 0 600 800">` +
    `<rect width="600" height="800" fill="hsl(${hue},45%,78%)"/>` +
    `<circle cx="300" cy="320" r="120" fill="hsl(${hue},35%,62%)"/>` +
    `<rect x="150" y="470" width="300" height="260" rx="150" fill="hsl(${hue},35%,62%)"/>` +
    `<text x="300" y="770" font-size="36" text-anchor="middle" fill="#fff">${label}</text></svg>`;
  return { id: "", bytes: new TextEncoder().encode(svg), type: "image/svg+xml" };
}

export function photoUrl(id: string): string {
  const exp = Math.floor(nowMs() / 1000) + 3600;
  return `/api/photo/${id}?exp=${exp}&sig=mock`;
}

function message(role: "agent" | "user", text: string, at = nowMs()): Message {
  db.seq += 1;
  return { seq: db.seq, role, text, created_at: isoShanghai(at) };
}

export function emptyProfile(): ProfileView {
  return {
    facts: [],
    extra_facts: [],
    preferences: [],
    rules: [],
    custom_checks: [],
    texts: { self_description: "", ideal_partner: "" },
  };
}

export function fullProfile(): ProfileView {
  return {
    facts: [
      { field: "nickname", label: "称呼", text: "小林", status: "known", visibility: "sayable", confirmed: true },
      { field: "birth_year", label: "出生年份", text: "1996 年", status: "known", visibility: "sayable", confirmed: true },
      { field: "height_cm", label: "身高", text: "165 厘米", status: "known", visibility: "sayable", confirmed: true },
      { field: "occupation", label: "职业", text: "产品经理", status: "known", visibility: "sayable", confirmed: true },
      { field: "district", label: "住在", text: "徐汇", status: "known", visibility: "sayable", confirmed: true },
      { field: "income_wan", label: "年收入", text: "30 万", status: "known", visibility: "ask_first", confirmed: true },
      { field: "assets_wan", label: "资产", text: "200 万", status: "known", visibility: "match_only", confirmed: true },
      { field: "weight_kg", label: "体重", text: "不愿透露", status: "declined", visibility: "sayable", confirmed: true },
      { field: "has_pet", label: "养宠物", text: "养了一只猫", status: "known", visibility: "sayable", confirmed: false },
    ],
    extra_facts: [{ topic: "出差", text: "每月有一半时间出差", visibility: "match_only", confirmed: true }],
    preferences: [
      { id: "p1", text: "对方 30 岁以下", strength: "hard", confirmed: true },
      { id: "p2", text: "身高最好 175 以上", strength: "soft", confirmed: true },
    ],
    rules: [{ id: "r1", text: "对方资产 1000 万以上时，年龄放宽到 35 岁", confirmed: true }],
    custom_checks: [{ id: "c1", text: "他介意我经常出差吗", confirmed: false }],
    texts: {
      self_description: "做产品的，平时爱看展，周末喜欢去郊外走走。",
      ideal_partner: "希望对方情绪稳定、有责任心，能一起分享生活里的小事。",
    },
  };
}

const TRANSCRIPT = [
  { speaker: "mine" as const, text: "你好，我家这位平时喜欢看展和徒步，想先了解一下：你家那位周末一般怎么过？" },
  { speaker: "theirs" as const, text: "他周末常去爬山，偶尔也会去美术馆，最近在学做饭。" },
  { speaker: "mine" as const, text: "那挺合得来的。他对将来要不要孩子有想法吗？" },
  { speaker: "theirs" as const, text: "这个他还没想好，我先不替他回答。" },
];

export function matchCard(id: string, status: MatchStatus, overrides: Partial<MatchCard> = {}): MatchCard {
  return {
    match_id: id,
    status,
    deadline: status === "deciding" ? isoShanghai(nowMs() + 47 * HOUR + 59 * 60_000) : null,
    other: { nickname: "阿哲", photos: ["p_other1", "p_other2"].map(photoUrl) },
    summary: "阿哲 31 岁，身高 180 厘米，在做软件开发。TA 这样介绍自己：喜欢户外，周末常去爬山，最近在学做饭。",
    match_points: ["你们都喜欢徒步", "你们都住在徐汇"],
    uncertain: ["还没问到 TA 对将来要不要孩子的想法"],
    transcript: TRANSCRIPT,
    plan: null,
    wechat: null,
    result_text: null,
    ...overrides,
  };
}

export const ENDED_TEXT = "这次没有匹配成功";

export function proposedPlan(): Plan {
  const d = new Date(nowMs() + 8 * HOUR + 3 * 24 * HOUR).toISOString().slice(0, 10);
  return { date: d, period: "afternoon", district: "徐汇", self_arranged: false };
}

// ---------------------------------------------------------------- 场景

export function addUser(id: string, phone: string, token?: string): MockUser {
  const user: MockUser = {
    id,
    phone,
    nickname: null,
    stage: "onboarding",
    pool: "not_ready",
    messages: [],
    scriptStep: 0,
    photos: [],
    profile: emptyProfile(),
    chatPending: true,
  };
  db.users.set(id, user);
  if (token) db.tokens.set(token, id);
  return user;
}

export function addMatch(card: MatchCard, extra: Partial<MockMatch> = {}): MockMatch {
  const m: MockMatch = {
    card,
    createdAt: nowMs() - db.matches.size * 1000,
    scheduleRound: 1,
    lastAvailability: null,
    lastFeedback: null,
    decision: null,
    lastBody: undefined,
    ...extra,
  };
  db.matches.set(card.match_id, m);
  return m;
}

/** 把假后端恢复成某个预设场景。场景里的用户已经登录，token 是 MOCK_TOKEN。 */
export function resetMockDb(scenario: Scenario = "new_user"): void {
  db.users.clear();
  db.tokens.clear();
  db.matches.clear();
  db.codeRequests.clear();
  db.loginFailures.clear();
  db.failNext.clear();
  db.seq = 1;
  db.otherPhotos.clear();
  db.otherPhotos.set("p_other1", { ...svgPhoto("阿哲", 200), id: "p_other1" });
  db.otherPhotos.set("p_other2", { ...svgPhoto("阿哲", 160), id: "p_other2" });

  const u = addUser("u_1", MOCK_PHONE, MOCK_TOKEN);
  u.messages.push(message("agent", GREETING, nowMs() - 2 * 24 * HOUR));
  if (scenario === "new_user") return;

  u.nickname = "小林";
  u.stage = "in_pool";
  u.pool = scenario === "in_pool_waiting" ? "waiting" : "matching";
  u.scriptStep = CHAT_SCRIPT.length;
  u.chatPending = false;
  u.profile = fullProfile();
  u.photos.push({ ...svgPhoto("小林", 340), id: "p_me1" });
  u.messages.push(message("user", "我叫小林", nowMs() - 2 * 24 * HOUR + 60_000));
  u.messages.push(message("agent", CHAT_SCRIPT[0]!, nowMs() - 2 * 24 * HOUR + 61_000));
  if (scenario === "in_pool_waiting") return;

  const id = "m_7";
  switch (scenario) {
    case "deciding":
      addMatch(matchCard(id, "deciding"));
      addMatch(matchCard("m_3", "ended", endedOverrides()), { createdAt: nowMs() - 10 * 24 * HOUR });
      break;
    case "both_yes":
      addMatch(matchCard(id, "availability", { deadline: isoShanghai(nowMs() + 40 * HOUR) }), { decision: "yes" });
      break;
    case "confirm_plan":
      addMatch(matchCard(id, "confirm_plan", { deadline: isoShanghai(nowMs() + 20 * HOUR), plan: proposedPlan() }),
        { decision: "yes" });
      break;
    case "arranged":
      addMatch(matchCard(id, "arranged", { plan: proposedPlan(), wechat: "azhe_2026" }), { decision: "yes" });
      break;
    case "feedback":
      addMatch(matchCard(id, "feedback", { deadline: isoShanghai(nowMs() + 60 * HOUR), plan: proposedPlan(),
        wechat: "azhe_2026" }), { decision: "yes" });
      break;
    case "ended":
      addMatch(matchCard(id, "ended", endedOverrides()));
      break;
  }
}

export function endedOverrides(text = ENDED_TEXT): Partial<MatchCard> {
  return { deadline: null, other: { nickname: "阿哲", photos: [] }, summary: null, match_points: [], uncertain: [],
    transcript: [], plan: null, wechat: null, result_text: text };
}

/** 模拟另一方或后台让配对进入某个状态（测试用）。 */
export function setMatchStatus(id: string, status: MatchStatus, overrides: Partial<MatchCard> = {}): void {
  const m = db.matches.get(id);
  if (!m) throw new Error(`没有配对 ${id}`);
  m.card = status === "ended"
    ? { ...m.card, status, ...endedOverrides(), ...overrides }
    : { ...m.card, status, ...overrides };
}

/** 让接下来 times 次匹配 "METHOD /api/path" 前缀的请求返回网络错误（测试用）。 */
export function failNext(methodAndPath: string, times = 1): void {
  db.failNext.set(methodAndPath, times);
}

export function currentUser(token: string | null): MockUser | undefined {
  const id = token ? db.tokens.get(token) : undefined;
  return id ? db.users.get(id) : undefined;
}

export function chatMessage(role: "agent" | "user", text: string): Message {
  return message(role, text);
}

resetMockDb("new_user");
