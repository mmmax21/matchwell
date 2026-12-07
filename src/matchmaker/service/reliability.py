"""可靠度的增减（PRD 9.3）。"""

from __future__ import annotations

from matchmaker.params import Params


def adjust(current: float, delta: float, params: Params) -> float:
    """加减后夹在 reliability_min 和 reliability_initial 之间（初始值就是上限）。"""
    value = current + delta
    return round(min(params.reliability_initial, max(params.reliability_min, value)), 9)
