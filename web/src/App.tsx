// 路由和全局外壳。业务规则全在后端：页面只按 /api/me 的 todo 和每个配对的 status 显示。

import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useState } from "react";
import {
  Navigate,
  Outlet,
  RouterProvider,
  createBrowserRouter,
  useLocation,
  useNavigate,
  type RouteObject,
} from "react-router";
import { ApiError, auth } from "./api/client";
import { useMe } from "./api/hooks";
import { TabBar } from "./components/TabBar";
import { AvailabilityPage } from "./pages/Availability";
import { ChatPage } from "./pages/Chat";
import { FeedbackPage } from "./pages/Feedback";
import { HomePage } from "./pages/Home";
import { LoginPage } from "./pages/Login";
import { MatchCardPage } from "./pages/MatchCard";
import { MatchesPage } from "./pages/Matches";
import { ProfilePage } from "./pages/Profile";
import { SettingsPage } from "./pages/Settings";
import "./styles/app.css";

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // 4xx 不重试（例如 401、404）；网络问题和 5xx 重试一次
        retry: (count, error) => count < 1 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
        refetchOnWindowFocus: true,
        staleTime: 5_000,
      },
      mutations: { retry: false },
    },
  });
}

/** 任何接口返回 401：清掉缓存，回到登录页，登录后回到原来的页面。 */
function UnauthorizedRedirect() {
  const navigate = useNavigate();
  const location = useLocation();
  const client = useQueryClient();
  useEffect(
    () =>
      auth.onUnauthorized(() => {
        client.clear();
        if (location.pathname !== "/login") {
          const next = location.pathname + location.search;
          navigate(`/login?next=${encodeURIComponent(next)}`, { replace: true });
        }
      }),
    [client, navigate, location],
  );
  return null;
}

function Root() {
  return (
    <div className="app">
      <UnauthorizedRedirect />
      <Outlet />
    </div>
  );
}

/** 需要登录的页面的外壳：没登录去登录页；停用的账号不显示底部标签。 */
function Shell() {
  const location = useLocation();
  const token = auth.get();
  const me = useMe();
  if (!token) {
    const next = location.pathname + location.search;
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />;
  }
  const blocked = me.data?.stage === "blocked";
  const detail = /^\/matches\/[^/]+/.test(location.pathname) || location.pathname === "/settings";
  const showTabs = !blocked && !detail;
  return (
    <div className={`shell${showTabs ? " shell-tabs" : ""}`}>
      <main className="shell-main">{blocked && location.pathname !== "/" ? <Navigate to="/" replace /> : <Outlet />}</main>
      {showTabs && <TabBar me={me.data} />}
    </div>
  );
}

export const routes: RouteObject[] = [
  {
    element: <Root />,
    children: [
      { path: "/login", element: <LoginPage /> },
      {
        element: <Shell />,
        children: [
          { path: "/", element: <HomePage /> },
          { path: "/chat", element: <ChatPage /> },
          { path: "/profile", element: <ProfilePage /> },
          { path: "/matches", element: <MatchesPage /> },
          { path: "/matches/:id", element: <MatchCardPage /> },
          { path: "/matches/:id/availability", element: <AvailabilityPage /> },
          { path: "/matches/:id/feedback", element: <FeedbackPage /> },
          { path: "/settings", element: <SettingsPage /> },
          { path: "*", element: <Navigate to="/" replace /> },
        ],
      },
    ],
  },
];

export function Providers({ client, children }: { client: QueryClient; children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

export function App() {
  const [client] = useState(makeQueryClient);
  const [router] = useState(() => createBrowserRouter(routes));
  return (
    <Providers client={client}>
      <RouterProvider router={router} />
    </Providers>
  );
}
