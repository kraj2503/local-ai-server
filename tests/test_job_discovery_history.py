from datetime import datetime, timedelta, timezone

from app.job_assistant.discovery_history import (
    calculate_discovery_freshness,
    classify_discovery_status,
)


def test_discovery_status_distinguishes_new_known_and_rediscovered_jobs():
    assert classify_discovery_status(is_new=True, was_active=None) == "new"
    assert classify_discovery_status(is_new=False, was_active=True) == "known"
    assert classify_discovery_status(is_new=False, was_active=False) == "rediscovered"


def test_discovery_freshness_uses_last_observed_time_and_clear_boundaries():
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    assert calculate_discovery_freshness(now, now=now) == "fresh"
    assert calculate_discovery_freshness(now - timedelta(days=7), now=now) == "fresh"
    assert calculate_discovery_freshness(now - timedelta(days=7, seconds=1), now=now) == "aging"
    assert calculate_discovery_freshness(now - timedelta(days=30), now=now) == "aging"
    assert calculate_discovery_freshness(now - timedelta(days=30, seconds=1), now=now) == "stale"


def test_discovery_freshness_handles_naive_datetimes_and_future_timestamps():
    now = datetime(2026, 12, 6)
    assert calculate_discovery_freshness(now - timedelta(days=2), now=now) == "fresh"
    assert calculate_discovery_freshness(now + timedelta(days=1), now=now) == "fresh"
