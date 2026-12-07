# 后端服务（阶段 3b）

把个人 agent（`intake`）、匹配算法（`matching`）和 agent 互聊（`dialogue`）接成一个能用的服务：数据库、HTTP 接口、
后台任务、第四步（看配对、决定、约见面、反馈）。接口约定见
`docs/superpowers/plans/2026-12-06-phase3-api-contract.md`，网页（3c）按它调用。

## 本地起服务

所有设置只从环境变量读，密钥和数据库密码不写进仓库：

| 环境变量 | 作用 | 默认 |
|---|---|---|
| `MATCHWELL_DATABASE_URL` | 数据库地址，例如 `postgresql+psycopg://user:pass@localhost/matchwell` 或 `sqlite+pysqlite:///var/matchwell.db` | 内存 SQLite（只适合测试，进程之间不共享） |
| `MATCHWELL_PHOTO_DIR` | 照片目录（不公开） | `var/photos` |
| `MATCHWELL_SIGNING_KEY` | 照片链接的签名密钥 | 每次启动随机（重启后旧链接失效） |
| `MATCHWELL_DEV_LOGIN` | 设为 `1` 时验证码固定为 `000000`；不设时登录接口返回 503 | 不设 |
| `MATCHWELL_CORS_ORIGINS` | 允许跨域的来源，逗号分隔（开发时是网页的本地地址） | 无 |
| `MATCHWELL_DAILY_MATCHING_TIME` | 每日匹配时刻（上海时间，`HH:MM`） | `10:00` |

```bash
export MATCHWELL_DATABASE_URL=sqlite+pysqlite:///var/matchwell.db
export MATCHWELL_DEV_LOGIN=1
export MATCHWELL_SIGNING_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
mkdir -p var
.venv/bin/uvicorn matchmaker.service.api:app --port 8000      # 第一次启动时自动建表
.venv/bin/python -m matchmaker.service.worker                 # 另开一个终端：每 60 秒 tick 一次
```

接口和 worker 必须连同一个数据库（所以不能用内存 SQLite）。这一阶段不接真实模型：`create_app` 不传 `models`
时，提取、回复都用假模型（提取永远返回空指令），聊天能走通但档案不会被填写。

## 模块

| 文件 | 内容 |
|---|---|
| `settings.py`、`clock.py` | 设置、时钟（上海时区；测试用 `FakeClock`） |
| `tables.py`、`db.py`、`repo.py` | 表定义、建库、存取（不含业务规则）。`matches.version` 是乐观锁 |
| `lifecycle.py` | 配对状态机，纯函数：`apply(配对, 事件)` 返回新配对和副作用 |
| `scheduling.py`、`reliability.py` | 约时间的重合计算、可靠度增减，纯函数 |
| `chat.py` | 个人 agent 接入：聊天、"问主人"的队列、入池状态变化、池子反馈、向量 |
| `matching_job.py` | 每日匹配（新配对只在这里产生） |
| `flow.py` | `transition`：状态机 → 带锁保存 → 副作用（通知、可靠度）。所有改配对的地方都经过它 |
| `dialogue_job.py` | 推进 agent 互聊、问主人、档案变化后重新校验、展示前检查 |
| `matches.py`、`views.py` | 第四步：待看队列、决定、约见面、反馈、暂停、删除账号；接口 JSON |
| `notify.py`、`photos.py` | 通知发件箱（只写库和日志，不发短信）；照片和 1 小时签名链接 |
| `api.py` | FastAPI 应用和全部路由；`build_runtime` 把上面的东西组装起来 |
| `worker.py` | `tick(now)` 和常驻循环 |
| `simulate.py` | 用虚拟用户走完整流程，检查不变量 |

## 配对状态

```
assigned ─DialogueStarted→ dialogue ⇄ waiting_owner（问主人，24 小时）
                            │
                            └─DialogueFinished→ ready（检查通过）或 review（不通过，待人工，不展示）
ready ─Shown→ deciding（48 小时，从展示给这个人那一刻起算）
deciding ─双方愿意→ scheduling（填空闲时间）─PlanComputed→ plan_proposed（确认方案）
         └ 一方不愿意或超时 → ended(not_matched)
scheduling/plan_proposed ─两轮都对不上或有人拒绝两次→ arranged（自己约，交换微信）
plan_proposed ─双方确认→ arranged（交换微信）─见面日过了→ awaiting_feedback ─→ ended(met/not_met/…)
任何阶段：HardFail（展示前悄悄结束；决定中→没有匹配成功；双方同意后不自动结束）、Cancelled（删号、停用）
```

从 assigned 到 plan_proposed 占名额；交换微信之后不占。每个用户同一时间最多一个"决定中"的配对，其余在待看队列里
（对方已经愿意的排前面，其余按双向分），没展示的不计时。

档案变化时（`on_profile_changed`）：展示前的配对重新校验，不满足就悄悄结束，满足的在推进或展示前按最新档案整份重建
对话；决定中不满足的结束并告诉双方"这次没有匹配成功"；已展示的配对按最新档案刷新展示材料。

## 后台 tick（`worker.tick`）

每次按顺序：

1. 上海时间过了每日匹配时刻且今天还没跑 → 每日匹配（`job_runs` 登记，一天只跑一次）。男女各 100 人是开闸条件：
   第一次达到时给所有人发"匹配开始了"，之后有人暂时离开池子（例如回答问题后在等复述确认）也不再停。
2. 推进所有 assigned、dialogue、waiting_owner 的配对：开始互聊、把要问主人的问题排进聊天、收集回答或超时、重新校验、
   建展示材料并检查。
3. 处理到期的超时：决定、填空闲时间、确认方案、见面日已过、反馈。
4. 见面前一天发提醒（自己约的没有确定日子，不提醒）。
5. 给有待看配对的用户刷新队列。

每个配对、每个用户各用一个事务，一个出错只记日志。同一时刻连续 tick 两次，第二次什么都不改。

## 模拟

```bash
.venv/bin/python -m matchmaker.service.simulate --pool benchmarks/matching/pools/launch.json --days 14 --seed 20261206
```

内存数据库、假时钟，每 15 分钟 tick 一次。虚拟用户按固定概率行动（被问到时八成回答、一成不想说、一成不理；
看到配对七成愿意、两成不愿意、一成不决定；见面后九成反馈）。池子里没有生成的事实，被问到时按字段字典随机给一个
固定的真相。打印漏斗、各结束原因的数量和不变量检查结果；有不变量不成立时退出码为 1。

## 这一阶段没做的

- 真实短信（登录验证码固定 `000000`，通知只写发件箱）、管理后台、举报和拉黑的接口、部署（阶段四）。
- 没有接真实模型；没有在 PostgreSQL 上跑过（测试和模拟都用 SQLite）。
- 个人 agent 入池后主动改写两段介绍、对新增硬条件的主动追问、手写文字模式下的提取（`intake` 的 README 里列为
  留给阶段三的事项，继续后延）。
- 商家合作和订位（产品上还没定稿，PRD 第 18 节）。约见面仍是交换微信。
- 拒绝原因的收集方式产品上还没定稿：后端存，网页这一版不显示。
