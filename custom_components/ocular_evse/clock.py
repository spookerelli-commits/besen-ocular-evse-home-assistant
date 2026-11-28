"""Clock comparison helpers for the Ocular EVSE."""

from __future__ import annotations

from datetime import datetime

CLOCK_DRIFT_THRESHOLD_SECONDS = 120
CLOCK_RECORD_MAX_DIFFERENCE_SECONDS = 6 * 60 * 60


def charging_record_clock_difference(
    charger_end_time: str | None,
    local_now: datetime,
) -> int | None:
    """Return charger wall-clock minus HA wall-clock in seconds.

    Charging records encode a timezone-free charger wall time.  Records that
    differ by more than six hours are treated as historical/replayed records,
    rather than evidence of the charger's current clock.
    """
    if not charger_end_time or local_now.tzinfo is None:
        return None
    try:
        charger_wall_time = datetime.strptime(
            charger_end_time, "%Y-%m-%d %H:%M:%S"
        )
    except ValueError:
        return None
    ha_wall_time = local_now.replace(tzinfo=None)
    difference = round((charger_wall_time - ha_wall_time).total_seconds())
    if abs(difference) > CLOCK_RECORD_MAX_DIFFERENCE_SECONDS:
        return None
    return difference
