import { formatTime } from "../lib/time";

export type BubbleState = "sent" | "sending" | "failed";

type Props = {
  role: "agent" | "user";
  text: string;
  createdAt?: string;
  state?: BubbleState;
  onRetry?: () => void;
};

// 换行保留、长内容在气泡内折行。写成行内样式，测试环境里也能检查到。
const textStyle = { whiteSpace: "pre-wrap", overflowWrap: "anywhere", wordBreak: "break-word" } as const;

/** 一条聊天消息。自己的在右边，agent 的在左边。 */
export function Bubble({ role, text, createdAt, state = "sent", onRetry }: Props) {
  return (
    <div className={`bubble-row bubble-row-${role}`}>
      <div className={`bubble bubble-${role}${state !== "sent" ? ` bubble-${state}` : ""}`} data-testid="bubble">
        <p className="bubble-text" style={textStyle}>{text}</p>
        {state === "sent" && createdAt && <time className="bubble-time" dateTime={createdAt}>{formatTime(createdAt)}</time>}
        {state === "sending" && <span className="bubble-time">发送中…</span>}
      </div>
      {state === "failed" && (
        <button type="button" className="bubble-retry" onClick={onRetry}>
          没发出去，点一下重试
        </button>
      )}
    </div>
  );
}

/** agent 正在输入。 */
export function TypingBubble() {
  return (
    <div className="bubble-row bubble-row-agent">
      <div className="bubble bubble-agent bubble-typing" role="status" aria-label="正在输入">
        <span /><span /><span />
      </div>
    </div>
  );
}
