"""时钟。服务里取"现在"一律通过 Clock，测试和模拟用 FakeClock。时间都带时区，用户的日期按上海时区理解。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Protocol
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc).astimezone(SHANGHAI)


class FakeClock:
    def __init__(self, start: datetime):
        if start.tzinfo is None:
            raise ValueError("FakeClock 的起始时间必须带时区")
        self._now = start.astimezone(SHANGHAI)

    def now(self) -> datetime:
        return self._now

    def advance(self, **timedelta_kwargs) -> datetime:
        self._now = self._now + timedelta(**timedelta_kwargs)
        return self._now

    def set(self, when: datetime) -> None:
        if when.tzinfo is None:
            raise ValueError("时间必须带时区")
        self._now = when.astimezone(SHANGHAI)


def local_date(when: datetime) -> date:
    """某个时刻在上海是哪一天。"""
    return when.astimezone(SHANGHAI).date()


def local_midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=SHANGHAI)
