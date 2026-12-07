import { expect, test, type Page } from "@playwright/test";

// 1×1 的 PNG，用来上传
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

/** 进入预设场景（假后端的数据在页面内存里，每次 goto 都会重来）。 */
async function scenario(page: Page, name: string, path = "/") {
  await page.goto(`${path}?mock=${name}`);
}

/** 在页面里模拟"对方做了什么"。 */
async function other(page: Page, step: "availabilityMatched" | "planAgreed", id = "m_7") {
  await page.evaluate(([s, i]) => window.__mock![s as "planAgreed"](i!), [step, id]);
}

/** 不刷新页面（刷新会清掉假后端的数据），从列表重新点进卡片。 */
async function reopenCard(page: Page) {
  await page.getByRole("link", { name: "返回" }).click();
  await page.getByRole("link", { name: /阿哲/ }).first().click();
}

test("新用户：登录 → 聊天几轮 → 上传照片 → 首页显示等待匹配", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel("手机号").fill("13800000000");
  await page.getByRole("button", { name: "获取验证码" }).click();
  await page.getByLabel("验证码").fill("000000");
  await page.getByRole("button", { name: "登录" }).click();
  await expect(page.getByText("我有个问题想问你")).toBeVisible();

  await page.getByRole("link", { name: "去聊天" }).click();
  const input = page.getByLabel("想说的话");
  const answers = ["我叫小林", "1996 年，165", "产品经理，住徐汇", "希望对方情绪稳定"];
  for (const [i, text] of answers.entries()) {
    await input.fill(text);
    await page.getByRole("button", { name: "发送" }).click();
    await expect(page.getByTestId("bubble")).toHaveCount(1 + (i + 1) * 2);
  }

  await page.getByRole("link", { name: "我的" }).click();
  await page.getByLabel("添加照片").setInputFiles({ name: "me.png", mimeType: "image/png", buffer: PNG });
  await expect(page.getByAltText("我的照片 1")).toBeVisible();

  await page.getByRole("link", { name: "首页" }).click();
  await expect(page.getByText("正在等更多人加入，匹配开始时会通知你")).toBeVisible();
});

test("决定中的配对：首页卡片 → 配对卡片（第一屏能看到照片）→ 愿意见面 → 等待对方", async ({ page }) => {
  await scenario(page, "deciding");
  await expect(page.getByText("有一位可能合适的人，来看看吧")).toBeVisible();
  await page.getByRole("link", { name: "去看看" }).click();
  const photo = page.getByAltText("阿哲的照片 1");
  await expect(photo).toBeVisible();
  await expect(photo).toBeInViewport();
  await page.getByRole("button", { name: "愿意见面" }).click();
  await expect(page.getByText(/你已经做了决定，等对方回复/)).toBeVisible();
});

test("双方同意：填空闲时间 → 确认方案 → 看到微信号", async ({ page }) => {
  await scenario(page, "both_yes");
  await page.getByRole("link", { name: "去填写" }).click();
  const firstRow = page.locator("tbody tr").first();
  await firstRow.getByRole("button").last().click();                  // 明天晚上
  await page.locator("tbody tr").nth(2).getByRole("button").first().click();
  await page.getByRole("button", { name: "徐汇" }).click();
  await page.getByLabel(/你的微信号/).fill("lin_2026");
  await page.getByRole("button", { name: "提交" }).click();
  await expect(page.getByText(/等对方回复/)).toBeVisible();

  await other(page, "availabilityMatched");
  await reopenCard(page);
  await expect(page.getByText(/见面方案：/)).toBeVisible();
  await expect(page.getByText("azhe_2026")).toHaveCount(0);
  await page.getByRole("button", { name: "可以" }).click();
  await expect(page.getByText(/等对方回复/)).toBeVisible();

  await other(page, "planAgreed");
  await reopenCard(page);
  await expect(page.getByText("azhe_2026")).toBeVisible();
  await expect(page.getByText(/第一次见面选人多的公共场所/)).toBeVisible();
});

test("见面反馈：三个问题 → 感谢 → 继续", async ({ page }) => {
  await scenario(page, "feedback");
  await page.getByRole("link", { name: "说一说" }).click();
  await page.getByRole("radio", { name: "见了" }).click();
  await page.getByRole("radio", { name: "愿意" }).click();
  await page.getByRole("radio", { name: "一致", exact: true }).click();
  await page.getByRole("button", { name: "提交" }).click();
  await expect(page.getByText("谢谢你告诉我！")).toBeVisible();
  await page.getByRole("button", { name: "继续" }).click();
  await expect(page).toHaveURL(/\/$/);
});

/** 每个页面：路径、用哪个场景、等到哪句话出现。 */
const PAGES = [
  { name: "login", path: "/login", mock: null, ready: "获取验证码" },
  { name: "home", path: "/", mock: "deciding", ready: "有一位可能合适的人，来看看吧" },
  { name: "chat", path: "/chat", mock: "in_pool_waiting", ready: "我叫小林" },
  { name: "profile", path: "/profile", mock: "in_pool_waiting", ready: "关于我" },
  { name: "matches", path: "/matches", mock: "deciding", ready: "等你决定" },
  { name: "match-card", path: "/matches/m_7", mock: "deciding", ready: "你们的共同点" },
  { name: "match-arranged", path: "/matches/m_7", mock: "arranged", ready: "azhe_2026" },
  { name: "match-ended", path: "/matches/m_7", mock: "ended", ready: "这次没有匹配成功" },
  { name: "availability", path: "/matches/m_7/availability", mock: "both_yes", ready: "徐汇" },
  { name: "feedback", path: "/matches/m_7/feedback", mock: "feedback", ready: "见面了吗？" },
  { name: "settings", path: "/settings", mock: "in_pool_waiting", ready: "删除账号" },
] as const;

async function open(page: Page, p: (typeof PAGES)[number]) {
  if (p.mock) await scenario(page, p.mock, p.path);
  else {
    await page.goto("/login");
    await page.evaluate(() => localStorage.clear());
    await page.goto(p.path);
  }
  await expect(page.getByText(p.ready, { exact: false }).first()).toBeVisible();
}

test("每个页面在 360 和 430 两种宽度下没有横向滚动条", async ({ page }) => {
  for (const width of [360, 430]) {
    await page.setViewportSize({ width, height: 800 });
    for (const p of PAGES) {
      await open(page, p);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, `${p.name} 在 ${width} 宽时横向多出 ${overflow}px`).toBeLessThanOrEqual(0);
    }
  }
});

test("每个页面截一张图（390 宽）", async ({ page }) => {
  for (const p of PAGES) {
    await open(page, p);
    // 有固定在底部的栏（标签栏、操作区）时，整页截图会把它画在中间，所以只截第一屏
    const pinned = await page.locator(".tabbar, .mc-actions:not(:empty), .profile-footer").count();
    await page.screenshot({ path: `e2e/screenshots/${p.name}.png`, fullPage: pinned === 0 });
  }
});
