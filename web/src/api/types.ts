// 接口约定（docs/superpowers/plans/2026-12-06-phase3-api-contract.md）里所有请求和响应的类型。
// 字段名、取值和约定一一对应，不要在这里加约定里没有的东西。

export type ErrorCode =
  | "bad_request"
  | "unauthorized"
  | "blocked"
  | "not_found"
  | "not_your_turn"
  | "invalid"
  | "too_many";

export type ErrorBody = { error: { code: ErrorCode | string; message: string } };

// ---------------------------------------------------------------- 登录

export type CodeRequest = { phone: string };
export type LoginRequest = { phone: string; code: string };
export type LoginResponse = { token: string; user_id: string };

// ---------------------------------------------------------------- 我

export type Stage = "onboarding" | "in_pool" | "paused" | "blocked";
export type PoolState = "not_ready" | "waiting" | "matching";
export type MatchTodoKind = "decide" | "availability" | "confirm_plan" | "feedback";
export type Todo = { kind: "chat" | "photo" } | { kind: MatchTodoKind; match_id: string };

export type Me = {
  user_id: string;
  nickname: string | null;
  stage: Stage;
  photo_count: number;
  pool: PoolState;
  todo: Todo[];
};

// ---------------------------------------------------------------- 聊天

export type Message = { seq: number; role: "agent" | "user"; text: string; created_at: string };
export type MessagesResponse = { messages: Message[] };
export type SendMessageRequest = { text: string };

// ---------------------------------------------------------------- 照片

export type Photo = { id: string; url: string };
export type PhotosResponse = { photos: Photo[] };

// ---------------------------------------------------------------- 档案

export type Visibility = "sayable" | "match_only" | "ask_first";

export type ProfileFact = {
  field: string;
  label: string;
  text: string;
  status: "known" | "declined";
  visibility: Visibility;
  confirmed: boolean;
};
export type ProfileExtraFact = { topic: string; text: string; visibility: Visibility; confirmed: boolean };
export type ProfilePreference = { id: string; text: string; strength: "hard" | "soft"; confirmed: boolean };
export type ProfileRule = { id: string; text: string; confirmed: boolean };
export type ProfileCustomCheck = { id: string; text: string; confirmed: boolean };

export type ProfileView = {
  facts: ProfileFact[];
  extra_facts: ProfileExtraFact[];
  preferences: ProfilePreference[];
  rules: ProfileRule[];
  custom_checks: ProfileCustomCheck[];
  texts: { self_description: string; ideal_partner: string };
};

// ---------------------------------------------------------------- 配对

export type MatchStatus =
  | "deciding"
  | "waiting_other"
  | "availability"
  | "waiting_availability"
  | "confirm_plan"
  | "waiting_plan"
  | "arranged"
  | "feedback"
  | "ended";

export type Period = "morning" | "afternoon" | "evening";

export type Plan = {
  date: string | null;
  period: Period | null;
  district: string | null;
  self_arranged: boolean;
};

export type MatchSummary = {
  match_id: string;
  status: MatchStatus;
  other_nickname: string;
  deadline: string | null;
  result_text: string | null;
};
export type MatchesResponse = { matches: MatchSummary[] };

export type TranscriptTurn = { speaker: "mine" | "theirs"; text: string };

export type MatchCard = {
  match_id: string;
  status: MatchStatus;
  deadline: string | null;
  other: { nickname: string; photos: string[] };
  summary: string | null; // ended 的卡片不带总结
  match_points: string[];
  uncertain: string[];
  transcript: TranscriptTurn[];
  plan: Plan | null;
  wechat: string | null;
  result_text: string | null;
};

export type StatusResponse = { status: MatchStatus };

export type DecisionRequest =
  | { decision: "yes" }
  | { decision: "no"; reason?: "looks" | "conditions" | "conversation" | "unsure"; note?: string };

export type Slot = { date: string; period: Period };
export type AvailabilityRequest = { slots: Slot[]; districts: string[]; wechat_id: string };
export type PlanRequest = { accept: boolean };

export type FeedbackRequest =
  | { met: "yes"; meet_again: boolean; as_described: boolean }
  | { met: "rescheduled"; new_date: string }
  | { met: "no" };

// ---------------------------------------------------------------- 其他

export type Meta = {
  districts: string[];
  periods: { key: Period; label: string }[];
  max_photos: number;
};
