"""Stable identity and chronological ordering for completed charging records."""

from datetime import datetime, timedelta, timezone


def record_identity(record: dict[str, object]) -> str:
    """Exclude receipt-time clock observations from the no-ID fallback key."""
    if record_id := str(record.get("charge_id") or ""):
        return record_id
    return repr(sorted((key, value) for key, value in record.items()
                       if key != "clock_difference_seconds"))


def record_sort_key(record: dict[str, object]) -> tuple[str, str]:
    """Sort by charger completion wall time, never by receipt order/host zone."""
    wall_time = ""
    for field, raw_field in (("end_time", "end_timestamp"), ("start_time", "start_timestamp")):
        value = record.get(field)
        if isinstance(value, str):
            try:
                wall_time = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").isoformat()
            except ValueError:
                pass
        if not wall_time:
            timestamp = record.get(raw_field)
            if isinstance(timestamp, int) and not isinstance(timestamp, bool) and timestamp > 0:
                try:
                    wall_time = (datetime.fromtimestamp(timestamp, timezone.utc)
                                 + timedelta(hours=8)).replace(tzinfo=None).isoformat()
                except (ValueError, OverflowError, OSError):
                    pass
        if wall_time:
            break
    return wall_time, record_identity(record)


def ordered_records(records: list[object]) -> list[dict[str, object]]:
    """Restore/retain at most the latest 100 unique records by charger time."""
    unique = {record_identity(record): record for record in records if isinstance(record, dict)}
    return sorted(unique.values(), key=record_sort_key)[-100:]
