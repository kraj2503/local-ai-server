from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

# Process-local cooldowns survive individual discovery service instances/runs,
# but intentionally require no schema migration. A process restart clears them.
_SOURCE_COOLDOWNS: dict[str, datetime] = {}
_SOURCE_FAILURE_COUNTS: dict[str, int] = {}

_NON_HOST_FAILURES = {
    "http_404_not_found",
    "invalid_url",
    "duplicate_url_skipped",
    "domain_skipped_after_previous_failure",
    "domain_in_cooldown",
    "domain_blocklisted",
    "ats_api_domain_blocklisted",
    "unsupported_content_type",
}


def is_persistable_source_failure(category: str) -> bool:
    """Return whether a result represents a host-level failure worth retaining."""
    return category.split(":", 1)[0] not in _NON_HOST_FAILURES


def cooldown_remaining(domain: str, *, now: datetime | None = None) -> float:
    current = now or datetime.now(timezone.utc)
    until = _SOURCE_COOLDOWNS.get(domain.casefold())
    if until is None:
        return 0.0
    seconds = (until - current).total_seconds()
    if seconds <= 0:
        _SOURCE_COOLDOWNS.pop(domain.casefold(), None)
        return 0.0
    return seconds


def mark_source_failure(
    domain: str,
    category: str,
    *,
    detail: str = "",
    now: datetime | None = None,
) -> float:
    """Apply a bounded host cooldown; 404 is deliberately URL-specific."""
    key = domain.casefold()
    if category == "http_404_not_found":
        return 0.0
    current = now or datetime.now(timezone.utc)
    failures = _SOURCE_FAILURE_COUNTS.get(key, 0) + 1
    _SOURCE_FAILURE_COUNTS[key] = failures
    if category == "http_429_rate_limited":
        match = re.search(r"retry-after:\s*(.+?)(?:\.\s|$)", detail, flags=re.I)
        retry_after = match.group(1).strip().rstrip(".") if match else ""
        seconds = 3600.0
        if retry_after:
            try:
                seconds = float(retry_after)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    seconds = (retry_at - current).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    pass
        seconds = max(60.0, min(seconds, 86400.0))
    elif category in {"tls_certificate_error", "http_403_access_restricted"}:
        seconds = 3600.0
    elif category == "dns_error":
        seconds = 1800.0
    elif category == "connection_timeout":
        seconds = 1800.0
    elif category == "http_5xx_server_error":
        seconds = min(300.0 * (2 ** min(failures - 1, 4)), 3600.0)
    else:
        seconds = 1800.0
    _SOURCE_COOLDOWNS[key] = current + timedelta(seconds=seconds)
    return seconds


def mark_source_success(domain: str) -> None:
    key = domain.casefold()
    _SOURCE_COOLDOWNS.pop(key, None)
    _SOURCE_FAILURE_COUNTS.pop(key, None)


def reset_source_health_for_tests() -> None:
    _SOURCE_COOLDOWNS.clear()
    _SOURCE_FAILURE_COUNTS.clear()
