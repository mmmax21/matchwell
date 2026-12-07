// 配对列表：需要我操作的排在上面并突出显示。

import { Link } from "react-router";
import { useMatches, useMe } from "../api/hooks";
import type { MatchStatus, MatchSummary } from "../api/types";
import { Button } from "../components/Button";
import { Countdown } from "../components/Countdown";
import { Notice } from "../components/Notice";
import { PageHeader } from "../components/PageHeader";
import { homeCard } from "./Home";

export const MY_TURN: ReadonlySet<MatchStatus> = new Set(["deciding", "availability", "confirm_plan", "feedback"]);

const STATUS_TEXT: Record<Exclude<MatchStatus, "deciding" | "ended">, string> = {
  waiting_other: "等对方决定",
  availability: "等你填空闲时间",
  waiting_availability: "等对方回复",
  waiting_plan: "等对方回复",
  confirm_plan: "等你确认见面方案",
  arranged: "已约好",
  feedback: "见面怎么样？",
};

function StatusLine({ m }: { m: MatchSummary }) {
  if (m.status === "deciding") {
    return (
      <>
        等你决定{m.deadline && <> · <Countdown deadline={m.deadline} /></>}
      </>
    );
  }
  if (m.status === "ended") return <>{m.result_text ?? "这次没有匹配成功"}</>;
  return <>{STATUS_TEXT[m.status]}</>;
}

/** 需要我操作的在前，其余保持后端给的顺序。 */
export function sortMatches(list: MatchSummary[]): MatchSummary[] {
  return [...list.filter((m) => MY_TURN.has(m.status)), ...list.filter((m) => !MY_TURN.has(m.status))];
}

export function MatchesPage() {
  const matches = useMatches();
  const me = useMe();
  return (
    <>
      <PageHeader title="配对" />
      <div className="page">
        {matches.isPending && <p className="card-hint">正在加载…</p>}
        {matches.isError && (
          <>
            <Notice kind="error">{matches.error.message}</Notice>
            <Button variant="secondary" onClick={() => void matches.refetch()}>再试一次</Button>
          </>
        )}
        {matches.data?.length === 0 && (
          <section className="card empty">
            {/* 用首页"没有待办时"的那句话：这里没有按钮，说待办（比如"我有个问题想问你"）会让人找不到去处 */}
            <p className="home-card-text">{me.data ? homeCard({ ...me.data, todo: [] }).text : "还没有配对"}</p>
          </section>
        )}
        {matches.data && matches.data.length > 0 && (
          <ul className="mlist">
            {sortMatches(matches.data).map((m) => {
              const mine = MY_TURN.has(m.status);
              return (
                <li key={m.match_id}>
                  <Link to={`/matches/${m.match_id}`} className={`mrow${mine ? " mrow-mine" : ""}${m.status === "ended" ? " mrow-ended" : ""}`}>
                    <span className="mrow-name">{m.other_nickname}</span>
                    <span className="mrow-status"><StatusLine m={m} /></span>
                    <span className="mrow-arrow" aria-hidden="true">›</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </>
  );
}
