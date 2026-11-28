"""Issue #1: invalid schedule times must not break packet processing.

Fixtures are synthetic. The issue supplied an hour=93 exception, not a raw
readback, so these tests reproduce the failure class without claiming a new
firmware layout. Real client/time entities run behind HA and BLE boundary stubs.
"""

import asyncio
from copy import deepcopy
from datetime import datetime, time, timezone
from unittest.mock import AsyncMock, Mock
import unittest

import test_startup_energy as harness

CLIENT, SENSOR, PROTOCOL, TIME = harness.load_integration(include_time=True)


def response(start=60, duration=120, status=3, day=None):
    payload = bytearray(PROTOCOL.repeated_schedule_records_payload(((True, 60, 120),) * 7))
    for index in range(7) if day is None else (day,):
        offset = 1 + index * 9
        payload[offset] = status
        payload[offset + 1:offset + 3] = start.to_bytes(2, "big")
        payload[offset + 3:offset + 5] = duration.to_bytes(2, "big")
    return bytes(payload)


class ScheduleReadbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = CLIENT.OcularEvseClient(Mock(), "00:00:00:00:00:00", "000000", "Test")
        self.client.state.authenticated = True
        self.client._send = AsyncMock()
        self.client._schedule_clock_sync_attempt = Mock()
        self.entities = [TIME.OcularScheduleTime(self.client, stop) for stop in (False, True)]
        self.entities += [TIME.OcularDailyScheduleTime(self.client, day, stop)
                          for day in range(7) for stop in (False, True)]
        self.published = []
        self.client.add_listener(lambda: self.published.append([e.native_value for e in self.entities]))

    def packet(self, data):
        return PROTOCOL.build_packet(b"TESTSER1", "000000", PROTOCOL.CMD_REPEATED_SCHEDULE_RESPONSE, data)

    async def test_hour_93_readback_is_ignored_without_publishing_bad_time(self):
        await self.client._process_packet(self.packet(response(start=93 * 60)))
        self.assertFalse(self.client.state.schedule_available)
        self.assertIsNone(self.client.state.schedule_last_received)
        self.assertIsNone(self.client.state.schedule_last_verified)
        self.assertFalse(self.client._schedule_refresh_response.is_set())
        self.assertIn("invalid", self.client.state.last_command_result.lower())
        self.client._send.assert_not_awaited()

    async def test_packet_worker_survives_invalid_schedule_and_handles_heartbeat(self):
        task = asyncio.create_task(self.client._packet_worker())
        try:
            self.client._packet_queue.put_nowait(self.packet(response(start=5580)))
            await asyncio.wait_for(self.client._packet_queue.join(), timeout=1)
            self.assertFalse(self.client._protocol_failed.is_set(), repr(self.client._protocol_error))
            heartbeat = PROTOCOL.build_packet(b"TESTSER1", "000000", PROTOCOL.CMD_HEARTBEAT)
            self.client._packet_queue.put_nowait(heartbeat)
            await asyncio.wait_for(self.client._packet_queue.join(), timeout=1)
            self.client._send.assert_awaited_once_with(PROTOCOL.CMD_HEARTBEAT_RESPONSE, b"\x01")
            self.assertFalse(task.done())
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_invalid_response_preserves_confirmed_schedule_and_pending_draft(self):
        await self.client._process_packet(self.packet(response()))
        self.client.stage_schedule_day_time(0, start_minute=90)
        self.client._schedule_refresh_response.clear()
        self.client._schedule_expected = ((True, 90, 120),) * 7
        previous = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.client.state.schedule_last_verified = previous
        state = deepcopy(self.client.state)
        await self.client._process_packet(self.packet(response(start=5580, day=6)))
        for attr in ("schedule_enabled_days", "schedule_start_minutes", "schedule_duration_minutes_by_day",
                     "schedule_draft_start_minutes", "schedule_draft_duration_minutes", "schedule_draft_dirty",
                     "schedule_available", "schedule_last_received", "schedule_last_verified"):
            self.assertEqual(getattr(self.client.state, attr), getattr(state, attr), attr)
        self.assertFalse(self.client._schedule_response.is_set())
        self.assertFalse(self.client._schedule_refresh_response.is_set())
        self.client._send.assert_not_awaited()

    async def test_valid_response_after_invalid_one_can_verify_pending_write(self):
        self.client._schedule_expected = ((True, 60, 120),) * 7
        await self.client._process_packet(self.packet(response(start=5580)))
        self.assertFalse(self.client._schedule_response.is_set())
        await self.client._process_packet(self.packet(response()))
        self.assertTrue(self.client.state.schedule_available)
        self.assertTrue(self.client._schedule_response.is_set())
        self.assertTrue(self.client._schedule_refresh_response.is_set())
        self.assertIsNotNone(self.client.state.schedule_last_verified)
        self.assertEqual(self.entities[0].native_value, time(1))
        self.assertEqual(self.entities[1].native_value, time(3))

    async def test_unused_disabled_sentinels_do_not_become_draft_times(self):
        await self.client._process_packet(self.packet(response(start=65535, duration=65535, status=1)))
        self.assertTrue(self.client.state.schedule_available)
        self.assertEqual(self.client.state.schedule_enabled_days, (False,) * 7)
        self.assertTrue(all(0 <= v < 1440 for v in self.client.state.schedule_start_minutes))
        self.assertTrue(0 <= self.client.state.schedule_start_minute < 1440)
        for entity in self.entities:
            self.assertIsInstance(entity.native_value, time)
        self.client._send.assert_not_awaited()

    async def test_disabled_sentinels_preserve_previously_known_day_times(self):
        await self.client._process_packet(self.packet(response(start=120)))
        await self.client._process_packet(self.packet(response(start=65535, duration=65535, status=1)))
        self.assertEqual(self.client.state.schedule_start_minutes, (120,) * 7)
        self.assertEqual(self.client.state.schedule_duration_minutes_by_day, (120,) * 7)

    async def test_bad_framed_schedule_payloads_do_not_fail_session(self):
        unknown = bytearray(response()); unknown[0] = 255
        for payload in (b"", b"\x02" + bytes(20), bytes(unknown), response(status=255)):
            with self.subTest(length=len(payload)):
                await self.client._process_packet(self.packet(payload))
                self.assertFalse(self.client.state.schedule_available)
                self.assertFalse(self.client._protocol_failed.is_set())
        self.client._send.assert_not_awaited()

    async def test_time_entities_return_unknown_for_bad_starts_not_wrapped_times(self):
        for invalid in (1440, 5580, 65535, -1, None):
            with self.subTest(start=invalid):
                self.client.state.schedule_draft_start_minutes = (invalid,) * 7
                for entity in self.entities:
                    self.assertIsNone(entity.native_value)

    async def test_stop_entities_return_unknown_for_invalid_duration(self):
        for duration in (0, 1441, 65535, None):
            self.client.state.schedule_draft_start_minutes = (60,) * 7
            self.client.state.schedule_draft_duration_minutes = (duration,) * 7
            for entity in self.entities:
                self.assertEqual(entity.native_value, None if entity._is_stop else time(1))

    async def test_midnight_overnight_and_full_day_values_still_work(self):
        for start, duration in ((0, 1), (1439, 1), (1380, 120), (90, 1440)):
            with self.subTest(start=start, duration=duration):
                await self.client._process_packet(self.packet(response(start=start, duration=duration)))
                expected_stop = (start + duration) % 1440
                for entity in self.entities:
                    minute = expected_stop if entity._is_stop else start
                    self.assertEqual(entity.native_value, time(minute // 60, minute % 60))

    async def test_parser_rejects_enabled_out_of_range_fields_on_any_weekday(self):
        for day in range(7):
            for kwargs in ({"start": 1440}, {"start": 5580}, {"start": 65535},
                           {"duration": 0}, {"duration": 1441}, {"duration": 65535},
                           {"status": 2}, {"status": 255}):
                with self.subTest(day=day, **kwargs):
                    with self.assertRaises(ValueError):
                        PROTOCOL.parse_repeated_schedule(response(day=day, **kwargs))
