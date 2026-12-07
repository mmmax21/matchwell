// 每个接口一个查询或变更的 hook。页面只通过这里拿数据、发操作。

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { auth, request } from "./client";
import type { CodeRequest, LoginRequest, LoginResponse, Me, Message, MessagesResponse } from "./types";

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
