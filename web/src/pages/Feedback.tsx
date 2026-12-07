// 见面反馈：三个问题依次出现，都是点选。提交后问一句要不要先暂停。

import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import { ApiError } from "../api/client";
import { usePause, useSubmitFeedback } from "../api/hooks";
import type { FeedbackRequest } from "../api/types";
import { Button } from "../components/Button";
import { Choice } from "../components/Choice";
import { Notice } from "../components/Notice";
import { PageHeader } from "../components/PageHeader";
import { addDays, shanghaiDate } from "../lib/time";
import { CHANGED, type CardNotice } from "./MatchCard";

type Met = "yes" | "rescheduled" | "no";
type YesNo = "yes" | "no";

export function buildFeedback(met: Met | null, newDate: string, again: YesNo | null, same: YesNo | null,
  tomorrow: string): FeedbackRequest | null {
  if (met === "no") return { met: "no" };
  if (met === "rescheduled") return newDate >= tomorrow ? { met: "rescheduled", new_date: newDate } : null;
  if (met === "yes" && again && same) return { met: "yes", meet_again: again === "yes", as_described: same === "yes" };
  return null;
}

export function FeedbackPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const submit = useSubmitFeedback(id);
  const pause = usePause();
  const tomorrow = addDays(shanghaiDate(new Date()), 1);
  const [met, setMet] = useState<Met | null>(null);
  const [newDate, setNewDate] = useState("");
  const [again, setAgain] = useState<YesNo | null>(null);
  const [same, setSame] = useState<YesNo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const body = buildFeedback(met, newDate, again, same, tomorrow);

  function onSubmit() {
    if (!body || submit.isPending) return;
    setError(null);
    submit.mutate(body, {
      onSuccess: () => setDone(true),
      onError: (err) => {
        if (err instanceof ApiError && err.status === 409) {
          navigate(`/matches/${id}`, { replace: true, state: { notice: CHANGED } satisfies CardNotice });
        } else {
          setError(err instanceof ApiError ? err.message : "没提交上，稍后再试一下");
        }
      },
    });
  }

  function onPause() {
    setError(null);
    pause.mutate(undefined, {
      onSuccess: () => navigate("/", { replace: true }),
      onError: (err) => {
        if (err instanceof ApiError && err.status === 409) navigate("/", { replace: true });
        else setError(err instanceof ApiError ? err.message : "没暂停成功，稍后再试一下");
      },
    });
  }

  if (done) {
    return (
      <>
        <PageHeader title="见面怎么样" />
        <div className="page">
          <section className="card">
            <p className="home-card-text">谢谢你告诉我！</p>
            <p className="home-card-text">继续认识新的人，还是先暂停一下？</p>
            {error && <Notice kind="error">{error}</Notice>}
            <Button block onClick={() => navigate("/", { replace: true })} disabled={pause.isPending}>继续</Button>
            <Button block variant="secondary" loading={pause.isPending} loadingText="正在暂停…" onClick={onPause}>暂停</Button>
          </section>
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader title="见面怎么样" back={`/matches/${id}`} />
      <div className="page">
        <section className="card">
          <Choice legend="见面了吗？" value={met} onChange={setMet}
            options={[{ value: "yes", label: "见了" }, { value: "rescheduled", label: "改期了" }, { value: "no", label: "没见成" }]} />
          {met === "rescheduled" && (
            <label className="field">
              <span className="field-label">改到哪天</span>
              <input type="date" className="input" min={tomorrow} value={newDate} onChange={(e) => setNewDate(e.target.value)} />
            </label>
          )}
          {met === "yes" && (
            <>
              <Choice legend="愿意再见吗？" value={again} onChange={setAgain}
                options={[{ value: "yes", label: "愿意" }, { value: "no", label: "不了" }]} />
              <Choice legend="对方和资料一致吗？" value={same} onChange={setSame}
                options={[{ value: "yes", label: "一致" }, { value: "no", label: "不太一致" }]} />
            </>
          )}
        </section>
        {error && <Notice kind="error">{error}</Notice>}
        <Button block disabled={!body} loading={submit.isPending} loadingText="正在提交…" onClick={onSubmit}>提交</Button>
      </div>
    </>
  );
}
