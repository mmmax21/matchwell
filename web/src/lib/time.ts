// 时间一律按上海时区理解（接口里的时间带 +08:00，日期是 YYYY-MM-DD）。

import type { Period } from "../api/types";

export const TIME_ZONE = "Asia/Shanghai";
const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

export const PERIOD_LABELS: Record<Period, string> = { morning: "上午", afternoon: "下午", evening: "晚上" };

const dateFmt = new Intl.DateTimeFormat("en-CA", { timeZone: TIME_ZONE, year: "numeric", month: "2-digit", day: "2-digit" });

/** 某个时刻在上海是哪一天（YYYY-MM-DD）。 */
export function shanghaiDate(when: Date): string {
  return dateFmt.format(when);
}

/** 日期字符串加减天数（只做日历计算，不涉及时区）。 */
export function addDays(day: string, n: number): string {
  const [y, m, d] = day.split("-").map(Number) as [number, number, number];
  const t = new Date(Date.UTC(y, m - 1, d + n));
  return t.toISOString().slice(0, 10);
}

export function weekday(day: string): number {
  const [y, m, d] = day.split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
}

export function isWeekend(day: string): boolean {
  const w = weekday(day);
  return w === 0 || w === 6;
}

/** "12月13日 周六" */
export function formatDay(day: string): string {
  const [, m, d] = day.split("-").map(Number) as [number, number, number];
  return `${m}月${d}日 ${WEEKDAYS[weekday(day)]}`;
}

export type DayOption = { date: string; label: string; weekend: boolean };

/** 未来 count 天（从上海时间的明天开始）。 */
export function nextDays(now: Date, count = 14): DayOption[] {
  const today = shanghaiDate(now);
  return Array.from({ length: count }, (_, i) => {
    const date = addDays(today, i + 1);
    return { date, label: formatDay(date), weekend: isWeekend(date) };
  });
}

/** 倒计时文字："还剩 1 天 23 小时"、"还剩 5 小时 3 分钟"、"还剩 59 分钟"、"已到期"。 */
export function countdownText(deadline: string | Date, now: Date): string {
  const ms = new Date(deadline).getTime() - now.getTime();
  if (!(ms > 0)) return "已到期";
  const minutes = Math.floor(ms / 60_000);
  const days = Math.floor(minutes / (24 * 60));
  const hours = Math.floor((minutes % (24 * 60)) / 60);
  const mins = minutes % 60;
  if (days > 0) return hours > 0 ? `还剩 ${days} 天 ${hours} 小时` : `还剩 ${days} 天`;
  if (hours > 0) return mins > 0 ? `还剩 ${hours} 小时 ${mins} 分钟` : `还剩 ${hours} 小时`;
  return `还剩 ${Math.max(mins, 1)} 分钟`;
}

/** 消息时间："20:05"（今天）或 "12月6日 20:05"。 */
export function formatTime(iso: string, now: Date = new Date()): string {
  const when = new Date(iso);
  const hm = new Intl.DateTimeFormat("zh-CN", { timeZone: TIME_ZONE, hour: "2-digit", minute: "2-digit", hour12: false }).format(when);
  const day = shanghaiDate(when);
  if (day === shanghaiDate(now)) return hm;
  const [, m, d] = day.split("-").map(Number) as [number, number, number];
  return `${m}月${d}日 ${hm}`;
}
