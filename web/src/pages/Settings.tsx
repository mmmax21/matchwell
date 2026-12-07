// 设置：暂停或恢复匹配、退出登录、删除账号。

import { useState } from "react";
import { useNavigate } from "react-router";
import { ApiError } from "../api/client";
import { useDeleteAccount, useLogout, useMe, usePause, useResume } from "../api/hooks";
import { Button } from "../components/Button";
import { Notice } from "../components/Notice";
import { PageHeader } from "../components/PageHeader";

const CONFIRM_WORD = "删除";
const messageOf = (e: unknown) => (e instanceof ApiError ? e.message : "出了点问题，稍后再试一下");

function MatchingSection() {
  const me = useMe();
  const pause = usePause();
  const resume = useResume();
  const stage = me.data?.stage;
  const error = pause.error ?? resume.error;
  return (
    <section className="card" aria-labelledby="matching-title">
      <h2 id="matching-title" className="card-title">匹配</h2>
      {stage === "paused" && <p className="settings-state">匹配已暂停</p>}
      {stage === "in_pool" && <p className="settings-state">正在帮你匹配</p>}
      {(stage === "onboarding" || stage === undefined) && (
        <p className="settings-state">聊完、传好照片后就会开始匹配</p>
      )}
      <p className="card-hint">暂停后不会有新的配对，已经在进行的照常继续。</p>
      {error && <Notice kind="error">{messageOf(error)}</Notice>}
      {stage === "in_pool" && (
        <Button variant="secondary" block loading={pause.isPending} loadingText="正在暂停…" onClick={() => pause.mutate()}>
          暂停匹配
        </Button>
      )}
      {stage === "paused" && (
        <Button block loading={resume.isPending} loadingText="正在恢复…" onClick={() => resume.mutate()}>
          恢复匹配
        </Button>
      )}
    </section>
  );
}

export function SettingsPage() {
  const navigate = useNavigate();
  const logout = useLogout();
  const remove = useDeleteAccount();
  const [word, setWord] = useState("");

  return (
    <>
      <PageHeader title="设置" back="/profile" />
      <div className="page">
        <MatchingSection />

        <section className="card">
          <Button variant="secondary" block loading={logout.isPending} loadingText="正在退出…"
            onClick={() => logout.mutate(undefined, { onSettled: () => navigate("/login", { replace: true }) })}>
            退出登录
          </Button>
        </section>

        <section className="card" aria-labelledby="delete-title">
          <h2 id="delete-title" className="card-title">删除账号</h2>
          <p className="settings-note">
            会删掉你的聊天记录、档案、照片和所有配对记录，进行中的配对会取消。删掉之后不能恢复。
          </p>
          <label className="field">
            <span className="field-label">确定要删，请输入“{CONFIRM_WORD}”两个字</span>
            <input className="input" value={word} onChange={(e) => setWord(e.target.value)} autoComplete="off" />
          </label>
          {remove.isError && <Notice kind="error">{messageOf(remove.error)}</Notice>}
          <Button variant="danger" block disabled={word.trim() !== CONFIRM_WORD} loading={remove.isPending}
            loadingText="正在删除…" onClick={() => remove.mutate(undefined, { onSuccess: () => navigate("/login", { replace: true }) })}>
            确认删除账号
          </Button>
        </section>
      </div>
    </>
  );
}
