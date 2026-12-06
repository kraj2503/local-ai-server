from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

DiscoveryStatus = Literal["new", "known", "rediscovered"]
DiscoveryFreshness = Literal["fresh", "aging", "stale"]


def classify_discovery_status(*, is_new: bool, was_active: bool | None) -> DiscoveryStatus:
    """Classify how a listing relates to the database before this discovery run."""
    if is_new:
        return "new"
    return "known" if was_active else "rediscovered"


def calculate_discovery_freshness(
    last_seen_at: datetime,
    *,
    now: datetime | None = None,
) -> DiscoveryFreshness:
    """Describe how recently discovery last observed a listing, not live availability."""
    reference = now or datetime.now(timezone.utc)
    seen = last_seen_at
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)

    age = max(reference - seen, timedelta(0))
    if age <= timedelta(days=7):
        return "fresh"
    if age <= timedelta(days=30):
        return "aging"
    return "stale"
