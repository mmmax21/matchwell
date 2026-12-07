# 手机网页（阶段 3c）

申城有约的网页，给手机浏览器用（360 到 430 像素宽为主，桌面浏览器里居中、最宽 480 像素）。
只通过 `/api` 和后端通信，接口按 `docs/superpowers/plans/2026-12-06-phase3-api-contract.md`。
不接统计、埋点、第三方字体，也不会向别的地方发请求。

技术：Vite、React 19、TypeScript、React Router、TanStack Query、普通 CSS。
测试：Vitest + Testing Library（页面）、MSW（假后端）、Playwright（端到端）。

## 安装

需要 Node.js 22 或更高版本。

```bash
cd web
npm install
```

## 起开发服务器

**假后端（不需要后端，默认）：**

```bash
npm run dev            # 打开终端里显示的地址
```

假后端在浏览器里拦截 `/api`（MSW），数据只在页面内存里，**刷新页面就回到初始状态**。登录用
手机号 `13800000000`（或任何 1 开头的 11 位号码）、验证码 `000000`。

想直接看某个状态，在地址后面加 `?mock=<场景>`，会进入这个场景并自动登录：

| 场景 | 内容 |
|---|---|
| `new_user` | 刚注册：只有开场白，待办是聊天和照片 |
| `in_pool_waiting` | 资料齐了，在等更多人加入 |
| `deciding` | 有一个等我决定的配对（`m_7`），还有一个更早已结束的 |
| `both_yes` | 双方都愿意，等我填空闲时间 |
| `confirm_plan` | 方案出来了，等我确认 |
| `arranged` | 约好了，能看到对方微信号 |
| `feedback` | 见面日过了，等我反馈 |
| `ended` | 配对已结束 |

例如 `http://localhost:5173/matches/m_7?mock=deciding`。

在浏览器控制台里可以模拟"对方做了什么"：`__mock.otherSaysYes("m_7")`、`__mock.availabilityMatched("m_7")`、
`__mock.planAgreed("m_7")`、`__mock.planProposed("m_7")`；`__mock.reset("deciding")` 换场景。改完后从列表重新点进卡片
就能看到新状态（不要刷新，刷新会清掉假后端的数据）。

**真后端（阶段 3b）：**

先按 `src/matchmaker/service/README.md` 在 8000 端口起后端（本地开发要设 `MATCHWELL_DEV_LOGIN=1`，验证码就是
`000000`），然后：

```bash
npm run dev:real       # /api 代理到 http://localhost:8000，不需要设跨域
```

后端这一阶段没接真实模型：聊天只会回"好的。"，档案不会被填写；男女各 100 人之前不会开始匹配，所以真后端上
只能走到"传照片、等匹配"。配对相关的页面用假后端看。

## 测试

```bash
npm run typecheck      # 类型检查
npm test               # 页面和假后端的测试（Vitest，jsdom）
npm run build          # 打包到 dist/
npm run e2e            # 端到端（Playwright，390×844 手机尺寸，对着假后端）
```

`npm run e2e` 会自己起一个开发服务器（5174 端口），默认用本机装的 Chrome。没装 Chrome 的机器：

```bash
npx playwright install chromium
E2E_CHANNEL=chromium npm run e2e
```

端到端测试每次都会重新生成 `e2e/screenshots/` 里每个页面的截图（进 git，方便看样子）。有固定底栏的页面
只截第一屏，其余截整页。

## 目录

```
web/
  src/
    api/          types.ts（接口约定里的类型）、client.ts（请求封装、token、401）、hooks.ts（每个接口一个 hook）
    components/   按钮、提示、标题栏、底部标签、聊天气泡、照片、倒计时、单选
    pages/        每个页面一个文件，旁边是它的测试
    lib/time.ts   上海时区的日期、倒计时、时间格式
    mocks/        假后端：db.ts（数据和预设场景）、handlers.ts（每个接口）、scenario.ts（?mock= 和 __mock）
    styles/       tokens.css（颜色、字号、间距）、base.css、app.css
    test/         测试的公共设置和 renderApp
  e2e/            Playwright 测试和截图
```

几条约定：

- 页面上的状态只看 `/api/me` 的 `todo` 和每个配对的 `status`，不在网页里自己推算。
- token 存在 `localStorage`。任何接口返回 401 都清掉 token、回登录页，登录后回到原来的页面。
- 从不显示是谁不愿意、为什么，也不显示对方的择偶要求；"这次不了"只发 `{"decision":"no"}`。
- 微信号只在接口返回时显示。

## 加一个预设场景

1. 在 `src/mocks/db.ts` 的 `SCENARIOS` 里加名字。
2. 在同一个文件的 `resetMockDb` 的 `switch` 里加一段：用 `matchCard(id, 状态, 覆盖的字段)` 造卡片，用
   `addMatch(卡片, { decision, createdAt, … })` 放进去；用户本身的状态改 `u`（`stage`、`pool`、`photos` 等）。
3. 测试里用 `renderApp(路径, "新场景")`，浏览器里用 `?mock=新场景`。
