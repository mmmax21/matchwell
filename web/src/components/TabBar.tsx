import { NavLink } from "react-router";
import type { Me } from "../api/types";

const MATCH_KINDS = new Set(["decide", "availability", "confirm_plan", "feedback"]);

/** 底部四个标签。聊天、配对有待办时带小红点。 */
export function TabBar({ me }: { me: Me | undefined }) {
  const todo = me?.todo ?? [];
  const chatDot = todo.some((t) => t.kind === "chat");
  const matchDot = todo.some((t) => MATCH_KINDS.has(t.kind));
  const tabs = [
    { to: "/", label: "首页", dot: false, end: true },
    { to: "/chat", label: "聊天", dot: chatDot, end: false },
    { to: "/matches", label: "配对", dot: matchDot, end: false },
    { to: "/profile", label: "我的", dot: false, end: false },
  ];
  return (
    <nav className="tabbar" aria-label="主导航">
      {tabs.map((t) => (
        <NavLink key={t.to} to={t.to} end={t.end} className={({ isActive }) => `tab${isActive ? " tab-active" : ""}`}>
          <span className="tab-label">{t.label}</span>
          {t.dot && <span className="tab-dot" aria-label="有待办" />}
        </NavLink>
      ))}
    </nav>
  );
}
