"""约见面的时间和区域重合计算（PRD 12）。纯函数，不用模型。"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Sequence

from matchmaker.dictionary import FieldDictionary
from matchmaker.service.lifecycle import Availability, Plan

PERIOD_ORDER = {"morning": 0, "afternoon": 1, "evening": 2}
PERIOD_LABELS = {"morning": "上午", "afternoon": "下午", "evening": "晚上"}
MAX_DAYS_AHEAD = 14
_WECHAT = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{5,19}$")


def district_labels(dictionary: FieldDictionary) -> list[str]:
    """上海的区（中文名，按字段字典的顺序）。接口里的区都用中文名。"""
    fd = dictionary.get("district")
    return [dictionary.option_label("district", o) for o in fd.options or []]


def propose(a: Availability, b: Availability, today: date, *,
            district_order: Sequence[str] | None = None) -> Plan | None:
    """双方都有的时间段里最早的一个（同一天按上午、下午、晚上），日期必须在今天之后；
    区取双方都选了的区里排在最前的一个（给了 district_order 时按它，否则按字符串顺序）。任一没有重合返回 None。"""
    a_slots = {(s.date, s.period) for s in a.slots if s.date > today}
    b_slots = {(s.date, s.period) for s in b.slots if s.date > today}
    common_slots = sorted(a_slots & b_slots, key=lambda x: (x[0], PERIOD_ORDER[x[1]]))
    common_districts = set(a.districts) & set(b.districts)
    if not common_slots or not common_districts:
        return None
    if district_order is not None:
        rank = {d: i for i, d in enumerate(district_order)}
        district = min(common_districts, key=lambda d: (rank.get(d, len(rank)), d))
    else:
        district = min(common_districts)
    day, period = common_slots[0]
    return Plan(date=day, period=period, district=district, self_arranged=False)


def validate_availability(av: Availability, today: date, districts: Sequence[str]) -> list[str]:
    """返回所有问题（中文，给用户看）；空列表表示可以提交。"""
    problems: list[str] = []
    if not av.slots:
        problems.append("至少选一个时间段")
    last = today + timedelta(days=MAX_DAYS_AHEAD)
    for s in av.slots:
        if not (today < s.date <= last):
            problems.append(f"{s.date.isoformat()} 不在明天到 {MAX_DAYS_AHEAD} 天后之间")
    if len({(s.date, s.period) for s in av.slots}) != len(av.slots):
        problems.append("时间段有重复")
    if not av.districts:
        problems.append("至少选一个区")
    known = set(districts)
    problems += [f"{d} 不是上海的区" for d in av.districts if d not in known]
    if len(set(av.districts)) != len(av.districts):
        problems.append("区有重复")
    if not _WECHAT.match(av.wechat_id or ""):
        problems.append("微信号需要 6 到 20 位，以字母开头，只含字母、数字、下划线和减号")
    return problems
