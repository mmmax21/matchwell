"""阶段 3b Task 3：约见面的时间和区域重合计算。"""

from __future__ import annotations

from datetime import date

import pytest

from matchmaker.dictionary import load_dictionary
from matchmaker.service.lifecycle import Availability, Plan, Slot
from matchmaker.service.scheduling import district_labels, propose, validate_availability

TODAY = date(2026, 12, 6)
DISTRICTS = district_labels(load_dictionary())


def av(*slots, districts=("徐汇",), wx="abc123") -> Availability:
    return Availability(slots=[Slot(date=date.fromisoformat(d), period=p) for d, p in slots],
                        districts=list(districts), wechat_id=wx)


def test_district_labels_are_the_16_shanghai_districts():
    assert len(DISTRICTS) == 16 and DISTRICTS[:2] == ["黄浦", "徐汇"] and "浦东" in DISTRICTS


def test_earliest_common_slot_and_common_district():
    a = av(("2026-12-13", "afternoon"), ("2026-12-10", "evening"), ("2026-12-09", "morning"),
           districts=("静安", "徐汇", "长宁"))
    b = av(("2026-12-10", "evening"), ("2026-12-13", "afternoon"), districts=("长宁", "徐汇"))
    assert propose(a, b, TODAY, district_order=DISTRICTS) == Plan(date=date(2026, 12, 10), period="evening",
                                                                   district="徐汇")


def test_no_common_time_returns_none():
    assert propose(av(("2026-12-10", "evening")), av(("2026-12-10", "morning")), TODAY) is None


def test_no_common_district_returns_none():
    assert propose(av(("2026-12-10", "evening"), districts=("徐汇",)),
                   av(("2026-12-10", "evening"), districts=("静安",)), TODAY) is None


def test_same_day_prefers_morning_then_afternoon_then_evening():
    day = "2026-12-10"
    a = av((day, "evening"), (day, "afternoon"), (day, "morning"))
    assert propose(a, a, TODAY).period == "morning"
    b = av((day, "evening"), (day, "afternoon"))
    assert propose(a, b, TODAY).period == "afternoon"


def test_slot_today_or_in_the_past_is_ignored():
    a = av(("2026-12-06", "evening"), ("2026-12-05", "evening"), ("2026-12-08", "evening"))
    assert propose(a, a, TODAY).date == date(2026, 12, 8)
    assert propose(av(("2026-12-06", "evening")), av(("2026-12-06", "evening")), TODAY) is None


def test_result_is_independent_of_argument_order():
    a = av(("2026-12-10", "evening"), ("2026-12-11", "morning"), districts=("静安", "徐汇"))
    b = av(("2026-12-11", "morning"), ("2026-12-10", "evening"), districts=("徐汇", "静安"))
    assert propose(a, b, TODAY) == propose(b, a, TODAY)
    assert propose(a, b, TODAY, district_order=DISTRICTS) == propose(b, a, TODAY, district_order=DISTRICTS)
    assert propose(a, b, TODAY, district_order=DISTRICTS).district == "徐汇"


def test_valid_availability_has_no_problems():
    assert validate_availability(av(("2026-12-07", "evening"), ("2026-12-20", "morning"),
                                    districts=("徐汇", "浦东"), wx="Abc_12-3"), TODAY, DISTRICTS) == []


@pytest.mark.parametrize("bad", [
    av(("2026-12-06", "evening")),                         # 今天
    av(("2026-12-21", "evening")),                         # 15 天后
    av(("2026-12-10", "evening"), districts=("苏州",)),
    av(("2026-12-10", "evening"), wx="1abcdef"),           # 数字开头
    av(("2026-12-10", "evening"), wx="abc"),               # 太短
    av(("2026-12-10", "evening"), wx="a" * 21),            # 太长
    av(("2026-12-10", "evening"), wx="abc 123"),
    av(),                                                  # 没有时间段
    av(("2026-12-10", "evening"), districts=()),           # 没有区
    av(("2026-12-10", "evening"), ("2026-12-10", "evening")),
])
def test_validate_rejects_far_dates_unknown_district_bad_wechat_and_empty_lists(bad):
    assert validate_availability(bad, TODAY, DISTRICTS) != []
