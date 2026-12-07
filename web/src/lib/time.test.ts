import { describe, expect, it } from "vitest";
import { addDays, countdownText, formatDay, nextDays, shanghaiDate } from "./time";

const NOW = new Date("2026-12-06T20:00:00+08:00");

describe("time", () => {
  it("倒计时文字：47 小时 59 分 → “还剩 1 天 23 小时”；59 分 → “还剩 59 分钟”；已过 → “已到期”", () => {
    const at = (ms: number) => new Date(NOW.getTime() + ms);
    expect(countdownText(at((47 * 60 + 59) * 60_000), NOW)).toBe("还剩 1 天 23 小时");
    expect(countdownText(at(59 * 60_000), NOW)).toBe("还剩 59 分钟");
    expect(countdownText(at(5 * 3600_000 + 3 * 60_000), NOW)).toBe("还剩 5 小时 3 分钟");
    expect(countdownText(at(-1), NOW)).toBe("已到期");
    expect(countdownText("2026-12-06T20:00:00+08:00", NOW)).toBe("已到期");
  });

  it("未来 14 天的日期列表按上海时区算，从明天开始", () => {
    // UTC 16:30 已经是上海的第二天 00:30
    const late = new Date("2026-12-06T16:30:00Z");
    expect(shanghaiDate(late)).toBe("2026-12-07");
    const days = nextDays(late);
    expect(days).toHaveLength(14);
    expect(days[0]!.date).toBe("2026-12-08");
    expect(days[13]!.date).toBe("2026-12-21");
    expect(days.find((d) => d.date === "2026-12-12")!.weekend).toBe(true);
    expect(days.find((d) => d.date === "2026-12-14")!.weekend).toBe(false);
  });

  it("日期加减和中文日期", () => {
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(formatDay("2026-12-13")).toBe("12月13日 周日");
  });
});
