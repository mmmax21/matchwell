import { Link } from "react-router";
import { useMe } from "../api/hooks";
import type { Me, Todo } from "../api/types";
import { Button } from "../components/Button";
import { Notice } from "../components/Notice";

type Card = { text: string; to?: string; action?: string };

/** 首页的卡片：按 todo 的第一项决定；没有待办时按当前状态说一句话。 */
export function homeCard(me: Me): Card {
  const first: Todo | undefined = me.todo[0];
  if (me.stage === "blocked") return { text: "你的账号已停用，暂时不能继续使用。" };
  if (first) {
    switch (first.kind) {
      case "decide":
        return { text: "有一位可能合适的人，来看看吧", to: `/matches/${first.match_id}`, action: "去看看" };
      case "confirm_plan":
        return { text: "见面的时间和地点有方案了，确认一下", to: `/matches/${first.match_id}`, action: "去确认" };
      case "availability":
        return { text: "你们都愿意见面，说说你什么时候有空", to: `/matches/${first.match_id}/availability`, action: "去填写" };
      case "feedback":
        return { text: "见面怎么样？花十秒钟告诉我", to: `/matches/${first.match_id}/feedback`, action: "说一说" };
      case "chat":
        return { text: "我有个问题想问你", to: "/chat", action: "去聊天" };
      case "photo":
        return { text: "还差一张照片就可以开始了", to: "/profile", action: "去传照片" };
    }
  }
  if (me.stage === "onboarding") return { text: "我们接着聊，聊完就可以开始匹配", to: "/chat", action: "去聊天" };
  if (me.stage === "paused") return { text: "匹配已暂停", to: "/settings", action: "去设置" };
  if (me.pool === "waiting") return { text: "正在等更多人加入，匹配开始时会通知你" };
  return { text: "正在帮你留意合适的人，有消息会告诉你" };
}

export function HomePage() {
  const me = useMe();
  if (me.isPending) return <div className="page page-loading" aria-busy="true">加载中…</div>;
  if (me.isError || !me.data) {
    return (
      <div className="page">
        <Notice kind="error">没能加载，检查一下网络</Notice>
        <Button variant="secondary" onClick={() => void me.refetch()}>重试</Button>
      </div>
    );
  }
  const card = homeCard(me.data);
  const greeting = me.data.nickname ? `${me.data.nickname}，你好` : "你好";
  return (
    <div className="page home">
      <p className="home-greeting">{greeting}</p>
      <section className={`home-card${card.to ? " home-card-action" : ""}`} aria-label="现在要做的事">
        <p className="home-card-text">{card.text}</p>
        {card.to && card.action && (
          <Link to={card.to} className="btn btn-primary btn-block">
            {card.action}
          </Link>
        )}
      </section>
    </div>
  );
}
