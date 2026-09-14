"""Source adapters.

Every adapter implements ``fetch() -> AdapterResult``, owns its rate limit and
retry policy, and is tested against a recorded fixture. When a source changes
its shape, exactly one adapter breaks and the test tells you which.
"""

from shortlist.adapters.base import Adapter, MultiTargetAdapter
from shortlist.adapters.http import HttpClient, HttpError, RetryPolicy
from shortlist.adapters.ratelimit import RateLimiter, RateLimitPolicy

__all__ = [
    "Adapter",
    "HttpClient",
    "HttpError",
    "MultiTargetAdapter",
    "RateLimitPolicy",
    "RateLimiter",
    "RetryPolicy",
]
