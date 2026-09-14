"""Tier 2 aggregator adapters. Wide reach, lower precision, cheap to run."""

from shortlist.adapters.aggregators.adzuna import AdzunaAdapter
from shortlist.adapters.aggregators.arbeitnow import ArbeitnowAdapter
from shortlist.adapters.aggregators.himalayas import HimalayasAdapter
from shortlist.adapters.aggregators.hn_hiring import HnHiringAdapter
from shortlist.adapters.aggregators.jsearch import JSearchAdapter
from shortlist.adapters.aggregators.remoteok import RemoteOkAdapter
from shortlist.adapters.aggregators.remotive import RemotiveAdapter
from shortlist.adapters.aggregators.usajobs import UsaJobsAdapter

AGGREGATOR_ADAPTERS = (
    AdzunaAdapter,
    JSearchAdapter,
    RemotiveAdapter,
    RemoteOkAdapter,
    ArbeitnowAdapter,
    HimalayasAdapter,
    UsaJobsAdapter,
    HnHiringAdapter,
)

__all__ = [
    "AGGREGATOR_ADAPTERS",
    "AdzunaAdapter",
    "ArbeitnowAdapter",
    "HimalayasAdapter",
    "HnHiringAdapter",
    "JSearchAdapter",
    "RemoteOkAdapter",
    "RemotiveAdapter",
    "UsaJobsAdapter",
]
