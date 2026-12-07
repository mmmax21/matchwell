"""通知发件箱（PRD 14.1）。这一阶段只写进数据库并打日志，不真的发短信（阶段四）。

文案是固定的，不含任何个人信息（没有昵称、没有占位符）。
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from matchmaker.service import repo

log = logging.getLogger("matchmaker.service.notify")

NOTIFY_TEXTS: dict[str, str] = {
    "question": "你的助手有个问题想问你，打开聊天看看吧。",
    "new_match": "有新的配对可以看了。",
    "result": "你的一个配对有了结果，打开看看吧。",
    "availability": "双方都愿意见面！请填一下你最近的空闲时间。",
    "confirm_plan": "见面方案出来了，请确认一下。",
    "arranged": "见面已经约好了，可以在配对里看到对方的微信号。",
    "feedback": "见面之后感觉怎么样？请花一分钟告诉我们。",
    "meet_reminder": "明天有一个见面，别忘了哦。",
    "pool_open": "人数够了，匹配开始了！有合适的人会第一时间通知你。",
    "pool_closed": "你的资料需要补充一下才能继续匹配，打开聊天看看吧。",
}
KINDS = frozenset(NOTIFY_TEXTS)


def enqueue(session: Session, user_id: str, kind: str, dedupe_key: str, now: datetime) -> bool:
    """写一条通知；同一个 dedupe_key 只写一次，重复时返回 False。"""
    if kind not in KINDS:
        raise ValueError(f"未知的通知种类：{kind}")
    added = repo.outbox_add(session, user_id, kind, dedupe_key, now)
    if added:
        log.info("通知 %s -> %s：%s", kind, user_id, NOTIFY_TEXTS[kind])
    return added
