"""每日匹配（PRD 9.1、9.2）。新配对只在这里产生。"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from matchmaker.dictionary import FieldDictionary
from matchmaker.matching.context import MatchContext, PairHistory, pool_ready
from matchmaker.matching.engine import MatchCandidate, MatchEngine
from matchmaker.matching.semantic import UserVectors, VectorError
from matchmaker.params import Params
from matchmaker.profile import Profile
from matchmaker.service import notify, repo
from matchmaker.service.clock import local_date
from matchmaker.service.lifecycle import MatchRecord, occupies_slot
from matchmaker.service.tables import Block, Match

JOB_NAME = "daily_matching"


def ordered_pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def jsonable(value: Any) -> Any:
    """把匹配结果里的 dataclass、枚举、元组变成可以存 JSON 的结构。"""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, dict) or hasattr(value, "items"):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def current_pool(session: Session) -> list[Profile]:
    """池子 = 所有 in_pool 用户的档案。暂停、还在聊、停用、已删除的都不在里面。"""
    return [repo.load_profile(u).model_copy(update={"status": "in_pool", "user_id": u.id})
            for u in repo.users_with_status(session, "in_pool")]


def build_context(session: Session, today: date) -> MatchContext:
    active_counts: dict[str, int] = {}
    active_pairs: set[tuple[str, str]] = set()
    history: dict[tuple[str, str], PairHistory] = {}
    for m in repo.all_matches(session):
        key = ordered_pair(m.a_id, m.b_id)
        prev = history.get(key, PairHistory(0, None))
        ended = local_date(m.ended_at) if m.ended_at is not None else None
        last = max((d for d in (prev.last_ended, ended) if d is not None), default=None)
        history[key] = PairHistory(prev.times_paired + 1, last)
        if m.status != "ended":
            active_pairs.add(key)            # 两人之间有进行中的配对（包括交换微信之后、不占名额的阶段）就不再配
        if m.occupies_slot:
            for uid in (m.a_id, m.b_id):
                active_counts[uid] = active_counts.get(uid, 0) + 1
    blocked = {ordered_pair(b.user_id, b.other_id) for b in session.scalars(select(Block))}
    users = repo.users_with_status(session, "in_pool")
    return MatchContext(
        active_counts=active_counts, active_pairs=frozenset(active_pairs), blocked=frozenset(blocked),
        history=history, reliability={u.id: u.reliability for u in users},
        waiting_days={u.id: max(0, (today - u.waiting_since).days) for u in users if u.waiting_since is not None})


def current_vectors(session: Session, pool: list[Profile]) -> dict[str, UserVectors]:
    """向量表里指纹和当前两段文字一致的才用；不一致的当作没有。"""
    texts = {p.user_id: p.texts for p in pool}
    out: dict[str, UserVectors] = {}
    for row in repo.all_vectors(session):
        t = texts.get(row.user_id)
        if t is None or row.self_vec is None or row.want_vec is None:
            continue
        hashes = (hashlib.sha256(t.self_description.encode("utf-8")).hexdigest(),
                  hashlib.sha256(t.ideal_partner.encode("utf-8")).hexdigest())
        if (row.self_sha256, row.want_sha256) != hashes:
            continue
        try:
            out[row.user_id] = UserVectors(tuple(row.self_vec), tuple(row.want_vec), source_hashes=hashes)
        except VectorError:
            continue
    if out and len({len(v.self_vec) for v in out.values()} | {len(v.want_vec) for v in out.values()}) != 1:
        return {}                     # 维度不一致（换过向量模型）：整体不用，退回结构分
    return out


def _scores(c: MatchCandidate) -> dict:
    return {"mutual": c.mutual, "a_to_b": c.a_to_b, "b_to_a": c.b_to_a, "structural": list(c.structural),
            "semantic": list(c.semantic), "llm_score": c.llm_score, "ranking": c.ranking}


def run_daily_matching(session: Session, dictionary: FieldDictionary, params: Params, today: date, now: datetime,
                       *, reranker=None) -> list[str]:
    """同一天只跑一次（job_runs 里登记）。返回新配对的 id。"""
    if not repo.claim_job_run(session, JOB_NAME, today.isoformat(), now):
        return []
    pool = current_pool(session)
    # 最低人数是开闸条件（PRD 9.1"达到之前不运行匹配"）：第一次达到后匹配就开始了，之后有人暂时离开池子不再停
    if not repo.has_job_run(session, "pool_open", "once"):
        if not pool_ready(pool, params, dictionary, today):
            return []
        repo.claim_job_run(session, "pool_open", "once", now)
        for p in pool:
            notify.enqueue(session, p.user_id, "pool_open", f"pool_open:{p.user_id}", now)
    # 匹配引擎每次运行也按最低人数把关（matching 模块不改）：开闸之后传给它的最低人数降到 1
    params = params.model_copy(update={"min_pool_per_gender": 1})
    by_id = {u.id: u for u in repo.users_with_status(session, "in_pool")}
    engine = MatchEngine(dictionary, params, vectors=current_vectors(session, pool) or None,
                         context=build_context(session, today), reranker=reranker)
    created: list[str] = []
    for c in engine.assign_candidates(pool, today):
        a, b = by_id[c.a_id], by_id[c.b_id]
        mid = repo.match_id(c.a_id, c.b_id, today)
        record = MatchRecord.new(mid, c.a_id, c.b_id, now)
        m = repo.create_match(
            session, c.a_id, c.b_id, now, record=record.model_dump(mode="json"), status=record.status,
            a_version=a.profile_version, b_version=b.profile_version, scores=_scores(c),
            detail={"filter": jsonable(c.filter), "pending": {k: list(v) for k, v in c.pending.items()}}, day=today)
        m.occupies_slot = occupies_slot(record)
        a.waiting_since = b.waiting_since = today
        created.append(m.id)
    session.flush()
    return created


def pending_of(m: Match) -> dict[str, list[str]]:
    return dict((m.detail or {}).get("pending") or {})
