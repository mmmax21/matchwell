"""后台 tick（PRD 9.1、10、11、12）。`python -m matchmaker.service.worker` 每 60 秒调用一次。

一次 tick 按顺序做：① 过了每日匹配时刻且今天还没跑 → 每日匹配 ② 推进 agent 互聊 ③ 处理到期的超时事件
④ 见面前一天发提醒 ⑤ 给有待看配对的用户刷新队列。
每个配对、每个用户各用一个事务；一个出错只记日志，不影响其余的。所有动作都可以安全重复：同一时刻连续 tick 两次，
第二次什么都不改（每日匹配登记在 job_runs，通知按 dedupe_key 去重，状态变化有乐观锁）。
"""

from __future__ import annotations

import logging
import time as _time
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from matchmaker.service import dialogue_job, notify, repo
from matchmaker.service.clock import SHANGHAI, local_date
from matchmaker.service.db import session_scope
from matchmaker.service.flow import Deps, record_of
from matchmaker.service.matches import MatchService
from matchmaker.service.matching_job import run_daily_matching

log = logging.getLogger("matchmaker.service.worker")
TICK_SECONDS = 60


@dataclass
class TickReport:
    matched: list[str] = field(default_factory=list)        # 新配对
    advanced: int = 0                                        # 推进过的互聊配对
    due_events: int = 0                                      # 处理的超时事件
    reminders: int = 0                                       # 新发的见面提醒
    errors: list[str] = field(default_factory=list)


def tick(db_engine, deps: Deps, now: datetime, *, daily_matching_time: time = time(10, 0),
         reranker=None) -> TickReport:
    report = TickReport()
    matches = MatchService(deps)

    def guarded(what: str, fn) -> None:
        try:
            with session_scope(db_engine) as s:
                fn(s)
        except Exception as e:                                # noqa: BLE001  一个出错不影响其余的
            log.exception("tick：%s 出错", what)
            report.errors.append(f"{what}: {type(e).__name__}: {e}")

    # ① 每日匹配
    local = now.astimezone(SHANGHAI)
    if local.time() >= daily_matching_time:
        def daily(s) -> None:
            report.matched = run_daily_matching(s, deps.dictionary, deps.params, local.date(), now,
                                                reranker=reranker)
        guarded("daily_matching", daily)

    # ② 推进互聊
    with session_scope(db_engine) as s:
        dialogue_ids = [m.id for m in repo.matches_with_status(s, "assigned", "dialogue", "waiting_owner")]
    for mid in dialogue_ids:
        def advance(s, mid=mid) -> None:
            before = repo.get_match(s, mid).version
            dialogue_job.advance_one(s, deps, mid, now)
            report.advanced += int(repo.get_match(s, mid).version != before)
        guarded(f"advance {mid}", advance)

    # ③ 超时事件
    with session_scope(db_engine) as s:
        due_ids = [m.id for m in repo.matches_with_status(s, *MatchService.DUE_STATUSES)]
    for mid in due_ids:
        def process(s, mid=mid) -> None:
            n, _ = matches.process_due_one(s, mid, now)
            report.due_events += n
        guarded(f"due {mid}", process)

    # ④ 见面前一天提醒（自己约的没有确定的日子，不提醒）
    tomorrow = local_date(now) + timedelta(days=1)
    with session_scope(db_engine) as s:
        arranged = [m.id for m in repo.matches_with_status(s, "arranged")]
    for mid in arranged:
        def remind(s, mid=mid) -> None:
            m = repo.get_match(s, mid)
            rec = record_of(m)
            if rec.meet_date != tomorrow or rec.plan is None or rec.plan.self_arranged:
                return
            for uid in rec.users:
                if notify.enqueue(s, uid, "meet_reminder", f"{mid}:{uid}:meet_reminder:{rec.meet_date}", now):
                    deps.chat_service.post_system_message(s, uid, notify.NOTIFY_TEXTS["meet_reminder"], now)
                    report.reminders += 1
        guarded(f"remind {mid}", remind)

    # ⑤ 刷新待看队列（包括刚处理完超时、刚变成 ready 的配对）
    with session_scope(db_engine) as s:
        users = sorted({u for m in repo.matches_with_status(s, "ready", "deciding") for u in (m.a_id, m.b_id)})
    for uid in users:
        guarded(f"queue {uid}", lambda s, uid=uid: matches.refresh_queue(s, uid, now))
    return report


def main() -> None:
    """常驻循环：每 60 秒调用一次 tick，异常只记日志不退出。"""
    from matchmaker.service.api import build_runtime
    from matchmaker.service.settings import Settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    rt = build_runtime(settings)
    log.info("worker 启动")
    while True:
        try:
            r = tick(rt.engine, rt.deps, rt.clock.now(), daily_matching_time=settings.daily_matching_time)
            if r.matched or r.due_events or r.reminders or r.errors:
                log.info("tick：新配对 %d，推进 %d，超时 %d，提醒 %d，出错 %d", len(r.matched), r.advanced,
                         r.due_events, r.reminders, len(r.errors))
        except Exception:                                     # noqa: BLE001
            log.exception("tick 出错")
        _time.sleep(TICK_SECONDS)


if __name__ == "__main__":
    main()
