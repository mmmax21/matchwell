// 和后端 /api 通信的唯一入口：自动带 token、把错误响应变成 ApiError、401 时清掉 token 并通知外壳回到登录页。

const TOKEN_KEY = "matchwell.token";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

/** 网络断了、请求没到后端时的错误。 */
export const NETWORK_MESSAGE = "网络好像不太稳定，稍后再试一下";

type Listener = () => void;
const unauthorizedListeners = new Set<Listener>();

export const auth = {
  get(): string | null {
    try {
      return localStorage.getItem(TOKEN_KEY);
    } catch {
      return null;
    }
  },
  set(token: string): void {
    localStorage.setItem(TOKEN_KEY, token);
  },
  clear(): void {
    localStorage.removeItem(TOKEN_KEY);
  },
  /** 返回取消订阅的函数。 */
  onUnauthorized(cb: Listener): () => void {
    unauthorizedListeners.add(cb);
    return () => unauthorizedListeners.delete(cb);
  },
};

function errorFrom(status: number, body: unknown): ApiError {
  const err = (body as { error?: { code?: unknown; message?: unknown } } | null)?.error;
  const code = typeof err?.code === "string" ? err.code : status >= 500 ? "server" : "unknown";
  const message = typeof err?.message === "string" && err.message ? err.message : "出了点问题，稍后再试一下";
  return new ApiError(status, code, message);
}

/**
 * 发一个请求。body 是普通对象时按 JSON 发，是 FormData 时按 multipart 发。
 * 204 返回 undefined。网络失败抛出 code 为 network 的 ApiError（status 为 0）。
 */
export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const token = auth.get();
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  let res: Response;
  try {
    // 相对路径按当前页面的地址补全（测试环境里 Node 的 fetch 不接受相对路径）
    const url = typeof window !== "undefined" ? new URL(path, window.location.href).toString() : path;
    res = await fetch(url, { method, headers, body: payload });
  } catch {
    throw new ApiError(0, "network", NETWORK_MESSAGE);
  }

  if (res.status === 204) return undefined as T;
  let data: unknown = null;
  const text = await res.text().catch(() => "");
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    // 只有当前还在用的 token 失效时才退出登录；换了账号或重新登录之后，旧请求迟到的 401 不算数
    if (res.status === 401 && auth.get() === token) {
      auth.clear();
      for (const cb of [...unauthorizedListeners]) cb();
    }
    throw errorFrom(res.status, data);
  }
  return data as T;
}
