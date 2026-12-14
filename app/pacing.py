"""Per-source pacing shared by every search, without storing account information.

A source that answers HTTP 429 doubles its request gap (up to MAX_GAP_SECONDS) and
only speeds up again after RECOVERY_SUCCESSES consecutive successful checks.
"""

RECOVERY_SUCCESSES = 8
MAX_GAP_SECONDS = 120


def restricted(gap, minimum):
    return min(max(MAX_GAP_SECONDS, minimum), max(gap, minimum) * 2)


def recovered(gap, successes, minimum):
    gap = max(gap, minimum)
    successes += 1
    if successes >= RECOVERY_SUCCESSES:
        return max(minimum, gap * 0.75), 0
    return gap, successes
