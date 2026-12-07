"""阶段 3b（后端服务）测试共用的工具。"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

import pytest

from matchmaker.intake.state import IntakeState
from matchmaker.profile import Profile
from matchmaker.service import repo
from matchmaker.service.clock import SHANGHAI, FakeClock
from matchmaker.service.db import create_all, make_engine, session_scope

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=SHANGHAI)


@pytest.fixture
def db():
    engine = make_engine("sqlite+pysqlite:///:memory:")
    create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def clock():
    return FakeClock(NOW)


def seed_users(engine, profiles: Iterable[Profile], *, now: datetime = NOW, photo_count: int = 1) -> list[str]:
    """把档案直接写成"已入池"的用户（id 沿用档案里的 user_id，手机号按顺序编）。"""
    ids = []
    with session_scope(engine) as s:
        start = len(repo.all_users(s))
        for n, profile in enumerate(profiles, start=start):
            profile = profile.model_copy(update={"status": "in_pool"})
            state = IntakeState(profile=profile, stage="done", photo_count=photo_count, ready_for_pool=True,
                                texts_confirmed=True, notice_acked=True)
            user = repo.create_user(s, f"139{n:08d}", now, user_id=profile.user_id)
            repo.save_intake_state(s, user, state)
            user.status = "in_pool"
            user.waiting_since = now.date()
            ids.append(user.id)
    return ids
