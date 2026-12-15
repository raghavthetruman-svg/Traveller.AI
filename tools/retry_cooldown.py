"""Helpers for respecting provider retry cooldowns.

Both public function names are retained for compatibility with the current
integration runner and earlier offline regression tests.
"""
from __future__ import annotations

import re

_MAX_RESEARCH_COOLDOWN_SECONDS = 60
_SAFETY_BUFFER_SECONDS = 2
_PATTERNS = (
    r"Retry cooldown:\s*(\d+)s",
    r"Skipping duplicate requests for another\s+(\d+)s",
)


def _reported_cooldowns(failed_destinations) -> list[int]:
    values: list[int] = []
    for item in failed_destinations or []:
        if not isinstance(item, dict):
            continue
        error = str(item.get("error", ""))
        for pattern in _PATTERNS:
            match = re.search(pattern, error, re.IGNORECASE)
            if match:
                values.append(int(match.group(1)))
    return values


def retry_cooldown_seconds(
    failed_destinations,
    default_seconds: int = 3,
) -> int:
    """Current runner API: reported cooldown + buffer; otherwise default."""
    if not failed_destinations:
        return 0
    values = _reported_cooldowns(failed_destinations)
    if not values:
        return max(0, int(default_seconds))
    return min(max(values), _MAX_RESEARCH_COOLDOWN_SECONDS) + _SAFETY_BUFFER_SECONDS


def get_retry_wait_seconds(
    failed_destinations,
    default_cooldown_seconds: int = 45,
) -> int:
    """Backward-compatible API used by earlier retry/identity tests.

    For failed requests, use the longest reported cooldown plus two seconds,
    or the configured default plus two seconds if no cooldown is reported.
    The wait is capped at 60 seconds plus the safety margin. Empty failures
    mean no retry wait is needed.
    """
    if not failed_destinations:
        return 0
    values = _reported_cooldowns(failed_destinations)
    seconds = max(values) if values else max(0, int(default_cooldown_seconds))
    return min(seconds, _MAX_RESEARCH_COOLDOWN_SECONDS) + _SAFETY_BUFFER_SECONDS
