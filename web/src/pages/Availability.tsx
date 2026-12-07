// 填空闲时间：未来 14 天 × 三个时段，选区，填微信号。

import { useMemo, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router";
import { ApiError } from "../api/client";
import { useMeta, useSubmitAvailability } from "../api/hooks";
import type { Period, Slot } from "../api/types";
import { Button } from "../components/Button";
import { Notice } from "../components/Notice";
import { PageHeader } from "../components/PageHeader";
import { nextDays, PERIOD_LABELS } from "../lib/time";
import { CHANGED, type CardNotice } from "./MatchCard";

export const WECHAT_RE = /^[A-Za-z][A-Za-z0-9_-]{5,19}$/;
const PERIODS: Period[] = ["morning", "afternoon", "evening"];
const slotKey = (date: string, p: Period) => `${date}|${p}`;

export function AvailabilityPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const meta = useMeta();
  const submit = useSubmitAvailability(id);
  const days = useMemo(() => nextDays(new Date(), 14), []);
  const [slots, setSlots] = useState<Set<string>>(new Set());
  const [districts, setDistricts] = useState<Set<string>>(new Set());
  const [wechat, setWechat] = useState("");
  const [error, setError] = useState<string | null>(null);

  const wechatOk = WECHAT_RE.test(wechat.trim());
  const ready = slots.size > 0 && districts.size > 0 && wechatOk && !submit.isPending;

  const toggle = (set: Set<string>, key: string) => {
    const next = new Set(set);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  };

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!ready) return;
    const body = {
      slots: days.flatMap((d) => PERIODS.filter((p) => slots.has(slotKey(d.date, p))).map((p): Slot => ({ date: d.date, period: p }))),
      districts: (meta.data?.districts ?? []).filter((d) => districts.has(d)),
      wechat_id: wechat.trim(),
    };
    setError(null);
    submit.mutate(body, {
      onSuccess: () => navigate(`/matches/${id}`, { replace: true }),
      onError: (err) => {
        if (err instanceof ApiError && err.status === 409) {
          navigate(`/matches/${id}`, { replace: true, state: { notice: CHANGED } satisfies CardNotice });
        } else {
          setError(err instanceof ApiError ? err.message : "没提交上，稍后再试一下");
        }
      },
    });
  }

  return (
    <>
      <PageHeader title="我什么时候有空" back={`/matches/${id}`} />
      <form className="page avail" onSubmit={onSubmit}>
        <section className="card" aria-labelledby="slots-title">
          <h2 id="slots-title" className="card-title">选你有空的时间</h2>
          <p className="card-hint">可以多选，选得越多越容易对上。</p>
          <table className="avail-table">
            <thead>
              <tr>
                <th scope="col"><span className="visually-hidden">日期</span></th>
                {PERIODS.map((p) => <th key={p} scope="col">{PERIOD_LABELS[p]}</th>)}
              </tr>
            </thead>
            <tbody>
              {days.map((d) => (
                <tr key={d.date} className={d.weekend ? "avail-weekend" : undefined} data-date={d.date}>
                  <th scope="row">
                    <span className="avail-date">{d.label.split(" ")[0]}</span>
                    <span className="avail-wk">{d.label.split(" ")[1]}</span>
                  </th>
                  {PERIODS.map((p) => {
                    const k = slotKey(d.date, p);
                    const on = slots.has(k);
                    return (
                      <td key={p}>
                        <button type="button" className={`slot${on ? " slot-on" : ""}`} aria-pressed={on}
                          aria-label={`${d.label} ${PERIOD_LABELS[p]}`} onClick={() => setSlots((s) => toggle(s, k))}>
                          {on ? "✓" : ""}
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className="card" aria-labelledby="districts-title">
          <h2 id="districts-title" className="card-title">在哪些区见面方便</h2>
          {meta.isError && <Notice kind="error">没能加载区的列表，稍后再试一下</Notice>}
          <div className="chips">
            {(meta.data?.districts ?? []).map((d) => {
              const on = districts.has(d);
              return (
                <button key={d} type="button" className={`chip${on ? " chip-on" : ""}`} aria-pressed={on}
                  onClick={() => setDistricts((s) => toggle(s, d))}>
                  {d}
                </button>
              );
            })}
          </div>
        </section>

        <section className="card">
          <label className="field">
            <span className="card-title">你的微信号</span>
            <input className="input" value={wechat} onChange={(e) => setWechat(e.target.value)} autoComplete="off"
              autoCapitalize="off" spellCheck={false} maxLength={20} />
            <span className="field-hint">确认见面后才会给对方看。</span>
          </label>
          {wechat.trim() !== "" && !wechatOk && (
            <p className="field-error">微信号是 6 到 20 位，字母开头，只能有字母、数字、下划线和减号</p>
          )}
        </section>

        {error && <Notice kind="error">{error}</Notice>}
        <Button type="submit" block disabled={!ready} loading={submit.isPending} loadingText="正在提交…">提交</Button>
      </form>
    </>
  );
}
