import { useEffect, useRef, useState } from "react";
import { countdownText } from "../lib/time";

/** 截止时间的倒计时。到期时调用一次 onExpire（比如重新加载卡片）。 */
export function Countdown({ deadline, onExpire }: { deadline: string; onExpire?: () => void }) {
  const [now, setNow] = useState(() => new Date());
  const fired = useRef(false);
  const expireRef = useRef(onExpire);
  expireRef.current = onExpire;

  const left = new Date(deadline).getTime() - now.getTime();

  useEffect(() => {
    fired.current = false;
  }, [deadline]);

  useEffect(() => {
    if (left <= 0) {
      if (!fired.current) {
        fired.current = true;
        expireRef.current?.();
      }
      return;
    }
    // 最多 30 秒更新一次；快到期时正好在到期那一刻更新
    const t = setTimeout(() => setNow(new Date()), Math.min(30_000, left + 50));
    return () => clearTimeout(t);
  }, [left]);

  return (
    <span className={`countdown${left <= 0 ? " countdown-over" : ""}`} role="timer">
      {countdownText(deadline, now)}
    </span>
  );
}
