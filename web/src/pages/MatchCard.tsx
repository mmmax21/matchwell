// 配对卡片：照片、昵称、总结、共同点、不确定的地方、两位 agent 的对话，底部是按状态变化的操作区。
// 页面上从不出现谁做了什么决定、为什么，也不出现对方的择偶要求。

import { useRef, useState, type UIEvent } from "react";
import { Link, useLocation, useParams } from "react-router";
import { ApiError } from "../api/client";
import { useAnswerPlan, useDecide, useMatchCard } from "../api/hooks";
import type { MatchCard, Plan } from "../api/types";
import { Button } from "../components/Button";
import { Countdown } from "../components/Countdown";
import { Notice } from "../components/Notice";
import { PageHeader } from "../components/PageHeader";
import { formatDay, PERIOD_LABELS } from "../lib/time";

export const CHANGED = "状态已经更新了";
/** 别的页面（填时间、反馈）遇到 409 时带着这个回到卡片页。 */
export type CardNotice = { notice?: string } | null;
const errorText = (e: unknown) =>
  e instanceof ApiError ? (e.status === 409 ? CHANGED : e.message) : "出了点问题，稍后再试一下";

function Photos({ urls, name }: { urls: string[]; name: string }) {
  const [index, setIndex] = useState(0);
  if (urls.length === 0) return null;
  const onScroll = (e: UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    if (el.clientWidth > 0) setIndex(Math.round(el.scrollLeft / el.clientWidth));
  };
  return (
    <section className="mc-photos" aria-label="照片">
      <div className="mc-photo-track" onScroll={onScroll}>
        {urls.map((u, i) => (
          <img key={u} src={u} alt={`${name}的照片 ${i + 1}`} className="mc-photo" />
        ))}
      </div>
      {urls.length > 1 && (
        <div className="mc-dots" aria-hidden="true">
          {urls.map((u, i) => (
            <span key={u} className={`mc-dot${i === index ? " mc-dot-on" : ""}`} />
          ))}
        </div>
      )}
    </section>
  );
}

function Section({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <section className="card" aria-label={title}>
      <h2 className="card-title">{title}</h2>
      <ul className="mc-points">
        {items.map((t, i) => <li key={i}>{t}</li>)}
      </ul>
    </section>
  );
}

function Transcript({ turns }: { turns: MatchCard["transcript"] }) {
  const [open, setOpen] = useState(false);
  if (turns.length === 0) return null;
  const rounds = Math.ceil(turns.length / 2);
  return (
    <section className="card">
      <button type="button" className="mc-transcript-toggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span>两位 agent 的对话</span>
        <span className="card-hint">{rounds} 轮 {open ? "收起" : "展开"}</span>
      </button>
      {open && (
        <ol className="mc-transcript">
          {turns.map((t, i) => (
            <li key={i} className={`mc-turn mc-turn-${t.speaker}`} data-speaker={t.speaker}>
              <span className="mc-turn-who">{t.speaker === "mine" ? "我这边的 agent" : "对方的 agent"}</span>
              <p className="mc-turn-text">{t.text}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function planText(plan: Plan): string {
  const parts = [plan.date ? formatDay(plan.date) : null, plan.period ? PERIOD_LABELS[plan.period] : null, plan.district];
  return parts.filter(Boolean).join(" · ");
}

function Wechat({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(id);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="mc-wechat">
      <span>对方的微信号：<strong className="mc-wechat-id">{id}</strong></span>
      <Button variant="secondary" onClick={() => void copy()} aria-live="polite">{copied ? "已复制" : "复制"}</Button>
    </div>
  );
}

function Actions({ card, onChanged }: { card: MatchCard; onChanged: () => void }) {
  const id = card.match_id;
  const decide = useDecide(id);
  const answer = useAnswerPlan(id);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const busy = useRef(false);            // 连点时只发一个请求

  function run<T>(m: { mutate: (b: T, o: object) => void }, body: T) {
    if (busy.current) return;
    busy.current = true;
    setError(null);
    m.mutate(body, {
      onError: (e: unknown) => {
        setError(errorText(e));
        if (e instanceof ApiError && e.status === 409) onChanged();
      },
      onSettled: () => {
        busy.current = false;
        setAsking(false);
      },
    });
  }

  const pending = decide.isPending || answer.isPending;
  const notice = error && <Notice kind="error">{error}</Notice>;

  switch (card.status) {
    case "deciding":
      return (
        <>
          {notice}
          <div className="mc-buttons">
            <Button variant="secondary" disabled={pending} onClick={() => setAsking(true)}>这次不了</Button>
            <Button loading={decide.isPending && !asking} loadingText="正在提交…" disabled={pending}
              onClick={() => run(decide, { decision: "yes" as const })}>
              愿意见面
            </Button>
          </div>
          {asking && (
            <div className="sheet-backdrop">
              <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="no-title">
                <p id="no-title" className="sheet-title">确定吗？对方不会知道是谁做的决定</p>
                <Button block loading={decide.isPending} loadingText="正在提交…"
                  onClick={() => run(decide, { decision: "no" as const })}>
                  确定，这次不了
                </Button>
                <Button variant="secondary" block disabled={decide.isPending} onClick={() => setAsking(false)}>再想想</Button>
              </div>
            </div>
          )}
        </>
      );
    case "waiting_other":
      return <>{notice}<p className="mc-wait">你已经做了决定，等对方回复。对方决定后我会告诉你。</p></>;
    case "availability":
      return (
        <>{notice}<Link to={`/matches/${id}/availability`} className="btn btn-primary btn-block">填一下我什么时候有空</Link></>
      );
    case "waiting_availability":
    case "waiting_plan":
      return <>{notice}<p className="mc-wait">等对方回复，有消息我会告诉你。</p></>;
    case "confirm_plan":
      return (
        <>
          {notice}
          {card.plan && <p className="mc-plan">见面方案：<strong>{planText(card.plan)}</strong></p>}
          <div className="mc-buttons">
            <Button variant="secondary" disabled={pending} loading={answer.isPending && answer.variables?.accept === false}
              loadingText="正在提交…" onClick={() => run(answer, { accept: false })}>
              换个时间
            </Button>
            <Button disabled={pending} loading={answer.isPending && answer.variables?.accept === true}
              loadingText="正在提交…" onClick={() => run(answer, { accept: true })}>
              可以
            </Button>
          </div>
        </>
      );
    case "arranged":
      return (
        <>
          {notice}
          {card.plan?.self_arranged ? (
            <p className="mc-plan">你们的时间没对上，加个微信自己约吧</p>
          ) : (
            card.plan && <p className="mc-plan">约好了：<strong>{planText(card.plan)}</strong></p>
          )}
          {card.wechat && <Wechat id={card.wechat} />}
          <p className="card-hint">第一次见面选人多的公共场所，把行程告诉一位朋友。</p>
        </>
      );
    case "feedback":
      return <>{notice}<Link to={`/matches/${id}/feedback`} className="btn btn-primary btn-block">说说见面怎么样</Link></>;
    case "ended":
      return notice || null;
  }
}

export function MatchCardPage() {
  const { id = "" } = useParams();
  const card = useMatchCard(id);
  const reload = () => void card.refetch();
  const carried = (useLocation().state as CardNotice)?.notice;

  if (card.isPending) {
    return <><PageHeader title="配对" back="/matches" /><div className="page page-loading">加载中…</div></>;
  }
  if (card.isError) {
    const gone = card.error instanceof ApiError && card.error.status === 404;
    return (
      <>
        <PageHeader title="配对" back="/matches" />
        <div className="page">
          <Notice kind="error">{gone ? "找不到这个配对了" : card.error.message}</Notice>
          {!gone && <Button variant="secondary" onClick={reload}>再试一次</Button>}
        </div>
      </>
    );
  }

  const c = card.data;
  const ended = c.status === "ended";
  return (
    <div className="mc">
      <PageHeader title={c.other.nickname} back="/matches" />
      {!ended && <Photos urls={c.other.photos} name={c.other.nickname} />}
      <div className="page">
        <div className="mc-name-row">
          <h2 className="mc-name">{c.other.nickname}</h2>
          {c.status === "deciding" && c.deadline && <Countdown deadline={c.deadline} onExpire={reload} />}
        </div>
        {carried && <Notice kind="info">{carried}</Notice>}
        {ended ? (
          <p className="home-card-text mc-result">{c.result_text ?? "这次没有匹配成功"}</p>
        ) : (
          <>
            {c.summary && <p className="mc-summary">{c.summary}</p>}
            <Section title="你们的共同点" items={c.match_points} />
            <Section title="还不确定的地方" items={c.uncertain} />
            <Transcript turns={c.transcript} />
          </>
        )}
      </div>
      <div className="mc-actions" aria-label="操作">
        <Actions card={c} onChanged={reload} />
      </div>
    </div>
  );
}
