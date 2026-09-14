"""Direct ATS adapters. Tier 1, and the reason this system is faster than a person."""

from shortlist.adapters.ats.ashby import AshbyAdapter
from shortlist.adapters.ats.base import AtsAdapter, AtsTarget
from shortlist.adapters.ats.greenhouse import GreenhouseAdapter
from shortlist.adapters.ats.lever import LeverAdapter
from shortlist.adapters.ats.recruitee import RecruiteeAdapter
from shortlist.adapters.ats.smartrecruiters import SmartRecruitersAdapter
from shortlist.adapters.ats.workable import WorkableAdapter

ATS_ADAPTERS: tuple[type[AtsAdapter], ...] = (
    GreenhouseAdapter,
    LeverAdapter,
    AshbyAdapter,
    WorkableAdapter,
    SmartRecruitersAdapter,
    RecruiteeAdapter,
)

__all__ = [
    "ATS_ADAPTERS",
    "AshbyAdapter",
    "AtsAdapter",
    "AtsTarget",
    "GreenhouseAdapter",
    "LeverAdapter",
    "RecruiteeAdapter",
    "SmartRecruitersAdapter",
    "WorkableAdapter",
]
