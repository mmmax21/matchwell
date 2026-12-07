// 每个接口一个查询或变更的 hook。页面只通过这里拿数据、发操作。

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { auth, request } from "./client";
import type { CodeRequest, LoginRequest, LoginResponse, Me } from "./types";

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
