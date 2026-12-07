// 每个接口一个查询或变更的 hook。页面只通过这里拿数据、发操作。

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { auth, request } from "./client";
import type {
  AvailabilityRequest,
  CodeRequest,
  LoginRequest,
  LoginResponse,
  DecisionRequest,
  FeedbackRequest,
  MatchCard,
  MatchesResponse,
  Me,
  Message,
  MessagesResponse,
  Meta,
  Photo,
  PhotosResponse,
  PlanRequest,
  ProfileView,
  StatusResponse,
} from "./types";

export const keys = {
  me: ["me"] as const,
  chat: ["chat"] as const,
  profile: ["profile"] as const,
  photos: ["photos"] as const,
  matches: ["matches"] as const,
  match: (id: string) => ["match", id] as const,
  meta: ["meta"] as const,
};

// ---------------------------------------------------------------- 登录

export function useRequestCode() {
  return useMutation({
    mutationFn: (body: CodeRequest) => request<void>("POST", "/api/auth/code", body),
  });
}

export function useLogin() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: LoginRequest) => request<LoginResponse>("POST", "/api/auth/login", body),
    onSuccess: (r) => {
      client.clear();
      auth.set(r.token);
    },
  });
}

export function useLogout() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => request<void>("POST", "/api/auth/logout"),
    onSettled: () => {
      auth.clear();
      client.clear();
    },
  });
}

// ---------------------------------------------------------------- 我

export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: () => request<Me>("GET", "/api/me"),
    enabled: auth.get() !== null,
    refetchInterval: 60_000,
  });
}

// ---------------------------------------------------------------- 聊天

export const CHAT_POLL_MS = 15_000;

/** 按 seq 合并、去重、排序。 */
export function mergeMessages(old: Message[] | undefined, add: Message[]): Message[] {
  const bySeq = new Map<number, Message>();
  for (const m of old ?? []) bySeq.set(m.seq, m);
  for (const m of add) bySeq.set(m.seq, m);
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

/**
 * 聊天记录。第一次取全部；之后每 15 秒只取最后一条之后的新消息并合并进来。
 * 页面不可见时 TanStack Query 会自动暂停轮询。
 */
export function useChatHistory() {
  const client = useQueryClient();
  return useQuery({
    queryKey: keys.chat,
    queryFn: async () => {
      const old = client.getQueryData<Message[]>(keys.chat);
      const last = old?.at(-1)?.seq;
      const path = last === undefined ? "/api/chat" : `/api/chat?after=${last}`;
      const r = await request<MessagesResponse>("GET", path);
      return mergeMessages(old, r.messages);
    },
    refetchInterval: CHAT_POLL_MS,
  });
}

export function useSendMessage() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (text: string) => request<MessagesResponse>("POST", "/api/chat", { text }),
    onSuccess: (r) => {
      client.setQueryData<Message[]>(keys.chat, (old) => mergeMessages(old, r.messages));
      void client.invalidateQueries({ queryKey: keys.me });   // 待办可能变了
    },
  });
}

// ---------------------------------------------------------------- 档案和照片

export const MAX_PHOTOS = 3;
export const MAX_PHOTO_BYTES = 8 * 1024 * 1024;
export const PHOTO_TYPES = ["image/jpeg", "image/png"];

export function useProfile() {
  return useQuery({ queryKey: keys.profile, queryFn: () => request<ProfileView>("GET", "/api/profile") });
}

export function usePhotos() {
  return useQuery({
    queryKey: keys.photos,
    queryFn: () => request<PhotosResponse>("GET", "/api/photos").then((r) => r.photos),
    staleTime: 5 * 60_000,      // 链接有有效期，不必频繁刷新
  });
}

export function useUploadPhoto() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<Photo>("POST", "/api/photos", form);
    },
    onSuccess: (p) => {
      client.setQueryData<Photo[]>(keys.photos, (old) => [...(old ?? []), p]);
      void client.invalidateQueries({ queryKey: keys.me });
    },
  });
}

export function useDeletePhoto() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => request<void>("DELETE", `/api/photos/${encodeURIComponent(id)}`),
    onSuccess: (_r, id) => {
      client.setQueryData<Photo[]>(keys.photos, (old) => (old ?? []).filter((p) => p.id !== id));
      void client.invalidateQueries({ queryKey: keys.me });
    },
  });
}

// ---------------------------------------------------------------- 配对

export function useMatches() {
  return useQuery({
    queryKey: keys.matches,
    queryFn: () => request<MatchesResponse>("GET", "/api/matches").then((r) => r.matches),
    staleTime: 0,               // 状态决定显示哪些按钮，每次打开都取最新的
    refetchInterval: 60_000,
  });
}

export function useMatchCard(id: string) {
  return useQuery({
    queryKey: keys.match(id),
    queryFn: () => request<MatchCard>("GET", `/api/matches/${encodeURIComponent(id)}`),
    staleTime: 0,
    refetchInterval: 60_000,
  });
}

/**
 * 配对上的一个操作（决定、确认方案、填时间、反馈）。成功后先把卡片换成返回的新状态，
 * 再重新取卡片、列表和 /api/me；出错（包括 409）时也重新取卡片，让页面显示最新状态。
 */
export function useMatchAction<B>(id: string, action: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: B) => request<StatusResponse>("POST", `/api/matches/${encodeURIComponent(id)}/${action}`, body),
    onSuccess: (r) => {
      client.setQueryData<MatchCard>(keys.match(id), (old) => (old ? { ...old, status: r.status } : old));
    },
    onSettled: (_r, err) => {
      void client.invalidateQueries({ queryKey: keys.match(id) });
      void client.invalidateQueries({ queryKey: keys.matches });
      if (!err) void client.invalidateQueries({ queryKey: keys.me });
    },
  });
}

export const useDecide = (id: string) => useMatchAction<DecisionRequest>(id, "decision");
export const useAnswerPlan = (id: string) => useMatchAction<PlanRequest>(id, "plan");
export const useSubmitAvailability = (id: string) => useMatchAction<AvailabilityRequest>(id, "availability");
export const useSubmitFeedback = (id: string) => useMatchAction<FeedbackRequest>(id, "feedback");

// ---------------------------------------------------------------- 其他和设置

export function useMeta() {
  return useQuery({ queryKey: keys.meta, queryFn: () => request<Meta>("GET", "/api/meta"), staleTime: Infinity });
}

function useMeChange(path: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => request<Me>("POST", path),
    onSuccess: (me) => client.setQueryData(keys.me, me),
  });
}

export const usePause = () => useMeChange("/api/me/pause");
export const useResume = () => useMeChange("/api/me/resume");

export function useDeleteAccount() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => request<void>("DELETE", "/api/me"),
    onSuccess: () => {
      auth.clear();
      client.clear();
    },
  });
}
