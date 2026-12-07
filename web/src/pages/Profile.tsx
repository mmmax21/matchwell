// 我的档案：最上面是照片，下面四块是 agent 记下的内容。想改什么都去聊天里说。

import type { ReactNode } from "react";
import { Link } from "react-router";
import { useProfile } from "../api/hooks";
import type { ProfileView, Visibility } from "../api/types";
import { Button } from "../components/Button";
import { Notice } from "../components/Notice";
import { PageHeader } from "../components/PageHeader";
import { PhotoUploader } from "../components/PhotoUploader";

export const VISIBILITY_LABELS: Record<Visibility, string> = {
  sayable: "对方能看到",
  match_only: "只用来匹配",
  ask_first: "先问我",
};

function Tag({ children, tone = "plain" }: { children: string; tone?: "plain" | "soft" | "warn" }) {
  return <span className={`tag tag-${tone}`}>{children}</span>;
}

function Pending({ confirmed }: { confirmed: boolean }) {
  return confirmed ? null : <Tag tone="warn">待确认</Tag>;
}

export function isEmptyProfile(p: ProfileView): boolean {
  return (
    p.facts.length + p.extra_facts.length + p.preferences.length + p.rules.length + p.custom_checks.length === 0 &&
    !p.texts.self_description.trim() &&
    !p.texts.ideal_partner.trim()
  );
}

function Row({ label, text, tags }: { label: string; text: string; tags: ReactNode }) {
  return (
    <li className="prow">
      <div className="prow-main">
        <span className="prow-label">{label}</span>
        <span className="prow-text">{text}</span>
      </div>
      <div className="prow-tags">{tags}</div>
    </li>
  );
}

function ProfileBody({ p }: { p: ProfileView }) {
  const looking = p.preferences.length + p.rules.length + p.custom_checks.length;
  return (
    <>
      <section className="card" aria-labelledby="about-title">
        <h2 id="about-title" className="card-title">关于我</h2>
        {p.facts.length + p.extra_facts.length === 0 ? (
          <p className="card-hint">还没聊到。</p>
        ) : (
          <ul className="plist">
            {p.facts.map((f) => {
              const declined = f.status === "declined";
              return (
                <Row
                  key={f.field}
                  label={f.label}
                  text={declined ? "不愿透露" : f.text}
                  tags={<>
                    {!declined && <Tag tone="soft">{VISIBILITY_LABELS[f.visibility]}</Tag>}
                    <Pending confirmed={f.confirmed} />
                  </>}
                />
              );
            })}
            {p.extra_facts.map((f, i) => (
              <Row
                key={`x${i}`}
                label={f.topic}
                text={f.text}
                tags={<><Tag tone="soft">{VISIBILITY_LABELS[f.visibility]}</Tag><Pending confirmed={f.confirmed} /></>}
              />
            ))}
          </ul>
        )}
      </section>

      <section className="card" aria-labelledby="looking-title">
        <h2 id="looking-title" className="card-title">我在找</h2>
        {looking === 0 ? (
          <p className="card-hint">还没聊到。</p>
        ) : (
          <ul className="plist">
            {p.preferences.map((x) => (
              <Row key={x.id} label={x.strength === "hard" ? "一定要" : "最好"} text={x.text} tags={<Pending confirmed={x.confirmed} />} />
            ))}
            {p.rules.map((x) => (
              <Row key={x.id} label="可以放宽" text={x.text} tags={<Pending confirmed={x.confirmed} />} />
            ))}
            {p.custom_checks.map((x) => (
              <Row key={x.id} label="想先问清楚" text={x.text} tags={<Pending confirmed={x.confirmed} />} />
            ))}
          </ul>
        )}
        <p className="card-hint">择偶要求只用来匹配，不会给对方看。</p>
      </section>

      <section className="card" aria-labelledby="self-title">
        <h2 id="self-title" className="card-title">我是这样的人</h2>
        <p className="ptext">{p.texts.self_description.trim() || "还没写。"}</p>
      </section>

      <section className="card" aria-labelledby="ideal-title">
        <h2 id="ideal-title" className="card-title">我想找什么样的人</h2>
        <p className="ptext">{p.texts.ideal_partner.trim() || "还没写。"}</p>
        <p className="card-hint">这段话只用来匹配，不会给对方看。</p>
      </section>
    </>
  );
}

export function ProfilePage() {
  const profile = useProfile();
  return (
    <div className="profile">
      <PageHeader title="我的" right={<Link to="/settings" className="page-link">设置</Link>} />
      <div className="page">
        <PhotoUploader />
        {profile.isPending && <p className="card-hint">正在加载…</p>}
        {profile.isError && (
          <>
            <Notice kind="error">{profile.error.message}</Notice>
            <Button variant="secondary" onClick={() => void profile.refetch()}>再试一次</Button>
          </>
        )}
        {profile.data && isEmptyProfile(profile.data) ? (
          <section className="card empty">
            <p className="home-card-text">我们还没聊过，先去聊聊吧</p>
            <Link to="/chat" className="btn btn-primary btn-block">去聊天</Link>
          </section>
        ) : (
          profile.data && <ProfileBody p={profile.data} />
        )}
      </div>
      <div className="profile-footer">
        <Link to="/chat" className="btn btn-secondary btn-block">想改什么，直接告诉我</Link>
      </div>
    </div>
  );
}
