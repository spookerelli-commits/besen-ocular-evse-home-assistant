"""Clock helper tests that run without Home Assistant."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest

_PATH = Path(__file__).parents[1] / "custom_components" / "ocular_evse" / "clock.py"
_SPEC = importlib.util.spec_from_file_location("ocular_evse_clock", _PATH)
assert _SPEC and _SPEC.loader
_CLOCK = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_CLOCK)


class ClockTests(unittest.TestCase):
    def test_record_difference_uses_local_wall_time(self):
        local = timezone(timedelta(hours=10, minutes=30))
        now = datetime(2026, 10, 5, 2, 30, 0, tzinfo=local)
        self.assertEqual(
            _CLOCK.charging_record_clock_difference(
                "2026-10-05 01:30:00", now
            ),
            -3600,
        )

    def test_small_record_delay_is_reported(self):
        local = timezone(timedelta(hours=9, minutes=30))
        now = datetime(2026, 8, 25, 6, 0, 9, tzinfo=local)
        self.assertEqual(
            _CLOCK.charging_record_clock_difference(
                "2026-08-25 06:00:00", now
            ),
            -9,
        )

    def test_historical_record_is_ignored(self):
        local = timezone(timedelta(hours=10, minutes=30))
        now = datetime(2026, 10, 5, 12, 0, 0, tzinfo=local)
        self.assertIsNone(
            _CLOCK.charging_record_clock_difference(
                "2026-10-04 05:59:00", now
            )
        )

    def test_invalid_or_missing_record_is_ignored(self):
        now = datetime(2026, 10, 5, 2, 30, 0, tzinfo=timezone.utc)
        self.assertIsNone(_CLOCK.charging_record_clock_difference(None, now))
        self.assertIsNone(
            _CLOCK.charging_record_clock_difference("not a time", now)
        )


if __name__ == "__main__":
    unittest.main()
