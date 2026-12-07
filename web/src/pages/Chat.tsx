// 和 agent 聊天。历史来自 useChatHistory（每 15 秒取一次新消息）；
// 正在发和没发出去的消息只存在这个页面里，成功后由服务器返回的消息替换。

import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { useChatHistory, useSendMessage } from "../api/hooks";
import { Bubble, TypingBubble } from "../components/Bubble";
import { Button } from "../components/Button";
import { Notice } from "../components/Notice";
import { PageHeader } from "../components/PageHeader";

export const MAX_CHARS = 2000;
const MAX_ROWS = 5;

type Pending = { id: number; text: string; state: "sending" | "failed" };

const charCount = (s: string) => Array.from(s.trim()).length;

export function ChatPage() {
  const history = useChatHistory();
  const send = useSendMessage();
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState<Pending[]>([]);
  const nextId = useRef(1);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const messages = history.data ?? [];
  const count = charCount(draft);
  const tooLong = count > MAX_CHARS;
  const busy = send.isPending;
  const canSend = count > 0 && !tooLong && !busy;

  // 有新内容时滚到最底
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, pending.length, busy]);

  // 输入框随内容长高，最多 5 行
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    const line = parseFloat(getComputedStyle(el).lineHeight) || 22;
    const padding = 20;
    el.style.height = `${Math.min(el.scrollHeight, line * MAX_ROWS + padding)}px`;
  }, [draft]);

  function deliver(item: Pending) {
    send.mutate(item.text, {
      onSuccess: () => setPending((ps) => ps.filter((p) => p.id !== item.id)),
      onError: () => setPending((ps) => ps.map((p) => (p.id === item.id ? { ...p, state: "failed" } : p))),
    });
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!canSend) return;
    const item: Pending = { id: nextId.current++, text: draft.trim(), state: "sending" };
    setPending((ps) => [...ps, item]);
    setDraft("");
    deliver(item);
  }

  function retry(id: number) {
    if (busy) return;
    const item = pending.find((p) => p.id === id);
    if (!item) return;
    const again = { ...item, state: "sending" as const };
    setPending((ps) => ps.map((p) => (p.id === id ? again : p)));
    deliver(again);
  }

  return (
    <div className="chat">
      <PageHeader title="聊天" />
      <div className="chat-list" aria-live="polite">
        {history.isPending && <p className="chat-hint">正在加载…</p>}
        {history.isError && !history.data && (
          <div className="chat-hint">
            <Notice kind="error">{history.error.message}</Notice>
            <Button variant="secondary" onClick={() => void history.refetch()}>再试一次</Button>
          </div>
        )}
        {messages.map((m) => (
          <Bubble key={m.seq} role={m.role} text={m.text} createdAt={m.created_at} />
        ))}
        {pending.map((p) => (
          <Bubble key={`p${p.id}`} role="user" text={p.text} state={p.state} onRetry={() => retry(p.id)} />
        ))}
        {busy && <TypingBubble />}
        <div ref={endRef} />
      </div>

      <form className="chat-composer" onSubmit={onSubmit}>
        {tooLong && (
          <Notice kind="error">一条最多 {MAX_CHARS} 字，现在 {count} 字，分几次发吧</Notice>
        )}
        <div className="chat-composer-row">
          <textarea
            ref={inputRef}
            className="input chat-input"
            aria-label="想说的话"
            placeholder="想说什么都可以"
            rows={1}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <Button type="submit" disabled={!canSend} aria-label="发送">发送</Button>
        </div>
      </form>
    </div>
  );
}
