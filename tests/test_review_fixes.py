"""Regression coverage for history, statistics, freshness and clock guards.

Run the real client/entity code with the existing HA/BLE boundary stubs.
No recorder, Bluetooth connection or Home Assistant server is required.
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock
import unittest

import test_startup_energy as harness


class ReviewFixTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.case = harness.StartupEnergyTests()
        self.case.setUp()
        self.client = self.case.client

    def record(self, name, day):
        return {"charge_id": name, "end_time": f"2026-11-{day:02d} 06:00:00",
                "session_energy_kwh": 10.0}

    def sensor(self, key):
        description = next(d for d in harness.SENSOR.SENSORS if d.key == key)
        return harness.SENSOR.OcularSensor(self.client, description)

    async def test_replayed_record_does_not_replace_newest(self):
        old, new = self.record("older", 27), self.record("newer", 28)
        self.client._publish_charging_record(old)
        self.client._publish_charging_record(new)
        self.assertFalse(self.client._publish_charging_record(old))
        self.assertEqual(self.client.state.last_charging_record, "newer")

    async def test_out_of_order_records_sorted_by_completion(self):
        self.client._publish_charging_record(self.record("newer", 28))
        self.client._publish_charging_record(self.record("older", 27))
        self.assertEqual(self.client.state.last_charging_record, "newer")
        self.assertEqual([r["charge_id"] for r in self.client.charging_records],
                         ["older", "newer"])

    async def test_restore_sorts_deduplicates_and_does_not_emit_events(self):
        old, new = self.record("older", 27), self.record("newer", 28)
        self.client._record_store.async_load = AsyncMock(return_value={"records": [new, old, new]})
        self.client._diagnostics_store.async_load = AsyncMock(return_value={})
        emitted = []
        self.client.add_charging_record_listener(emitted.append)
        await self.client.load_charging_records()
        self.assertEqual(self.client.state.last_charging_record, "newer")
        self.assertEqual(len(self.client.charging_records), 2)
        self.assertEqual(emitted, [])
        self.assertFalse(self.client._publish_charging_record(old))

    async def test_latest_hundred_are_retained_by_time(self):
        for day in range(102, 0, -1):
            self.client._publish_charging_record({"charge_id": str(day), "end_timestamp": day})
        self.assertEqual(len(self.client.charging_records), 100)
        self.assertEqual(self.client.state.last_charging_record, "102")
        self.assertEqual(self.client.charging_records[0]["charge_id"], "3")

    async def test_missing_id_deduplication_ignores_clock_observation(self):
        r = {"end_time": "2026-11-28 06:00:00", "session_energy_kwh": 10.0}
        self.assertTrue(self.client._publish_charging_record(dict(r, clock_difference_seconds=3)))
        self.assertFalse(self.client._publish_charging_record(dict(r, clock_difference_seconds=20)))

    async def schedule_response(self, expected, actual):
        self.client.state.authenticated = True
        self.client.state.schedule_draft_dirty = True
        self.client._schedule_expected = expected
        await self.case.packet(harness.PROTOCOL.CMD_REPEATED_SCHEDULE_RESPONSE,
                               harness.PROTOCOL.repeated_schedule_records_payload(actual))

    async def test_mismatch_records_receipt_but_not_verification(self):
        previous = datetime(2026, 11, 27, tzinfo=timezone.utc)
        self.client.state.schedule_last_verified = previous
        await self.schedule_response(((True, 60, 120),) * 7, ((True, 90, 120),) * 7)
        self.assertIsNotNone(self.client.state.schedule_last_received)
        self.assertEqual(self.client.state.schedule_last_verified, previous)
        self.assertFalse(self.client._schedule_response.is_set())
        self.assertIn("did not match", self.client.state.last_command_result)

    async def test_unsolicited_readback_does_not_claim_write_verification(self):
        await self.schedule_response(None, ((True, 60, 120),) * 7)
        self.assertIsNotNone(self.client.state.schedule_last_received)
        self.assertIsNone(self.client.state.schedule_last_verified)
        self.assertIn("received", self.client.state.last_command_result)

    async def test_matching_readback_verifies_write_and_clears_draft(self):
        records = ((True, 60, 120),) * 7
        await self.schedule_response(records, records)
        self.assertIsNotNone(self.client.state.schedule_last_verified)
        self.assertTrue(self.client._schedule_response.is_set())
        self.assertFalse(self.client.state.schedule_draft_dirty)

    async def test_disabled_days_accept_cleared_time_fields(self):
        expected = ((False, 60, 120),) * 7
        actual = ((False, 0, 1),) * 7
        await self.schedule_response(expected, actual)
        self.assertTrue(self.client._schedule_response.is_set())

    async def test_session_energy_unknown_and_reset_aware(self):
        sensor = self.sensor("session_energy")
        self.assertIsNone(sensor.native_value)
        self.assertEqual(sensor.entity_description.state_class, "total_increasing")
        self.client.state.authenticated = True
        await self.case.packet(harness.PROTOCOL.CMD_HEARTBEAT)
        self.assertIsNone(sensor.native_value)
        for amount in (1738, 0, 200):
            payload = bytearray(74)
            payload[1] = 14
            payload[2:18] = b"TESTSESSION00001"
            payload[63:67] = amount.to_bytes(4, "big")
            await self.case.packet(harness.PROTOCOL.CMD_CHARGE_STATUS, bytes(payload))
            self.assertAlmostEqual(sensor.native_value, amount * 0.01)
        self.assertIsNotNone(sensor.extra_state_attributes["measurement_received_at"])
        self.assertTrue(sensor.extra_state_attributes["session_active"])

    async def test_ac_and_session_timestamps_are_independent(self):
        self.client.state.authenticated = True
        await self.case.ac_status(100)
        self.assertIsNotNone(self.client.state.last_ac_status_received)
        self.assertIsNone(self.client.state.last_charge_status_received)
        self.assertIsNone(self.sensor("session_duration").native_value)
        self.assertIsNotNone(self.sensor("total_energy").extra_state_attributes["measurement_received_at"])

    async def test_rssi_describes_connection_snapshot(self):
        sensor = self.sensor("rssi")
        self.assertIn("connection", sensor.extra_state_attributes["sampling"])
        self.assertIsNone(sensor.extra_state_attributes["sampled_at"])

    async def test_manual_clock_rejects_unknown_stale_and_charging(self):
        for authenticated, fresh, output in ((False, True, 2), (True, False, 2),
                                             (True, True, None), (True, True, 1)):
            with self.subTest(authenticated=authenticated, fresh=fresh, output=output):
                self.client.state.authenticated = authenticated
                self.client._fresh_output_state = fresh
                self.client.state.raw_output_state = output
                with self.assertRaises(RuntimeError):
                    await self.client.synchronize_time()
        self.client._send.assert_not_awaited()

    async def test_manual_clock_rechecks_state_after_waiting_for_lock(self):
        self.client.state.authenticated = True
        self.client._fresh_output_state = True
        self.client.state.raw_output_state = 2
        await self.client._clock_sync_lock.acquire()
        task = asyncio.create_task(self.client.synchronize_time())
        await asyncio.sleep(0)
        self.client.state.raw_output_state = 1
        self.client._clock_sync_lock.release()
        with self.assertRaises(RuntimeError):
            await task
        self.client._send.assert_not_awaited()

    async def test_manual_idle_clock_requires_ack_and_labels_assumption(self):
        self.client.state.authenticated = True
        self.client._fresh_output_state = True
        self.client.state.raw_output_state = 2
        async def send(command, data):
            self.client._time_response_success = True
            self.client._time_response.set()
        self.client._send.side_effect = send
        await self.client.synchronize_time()
        self.assertIsNotNone(self.client.state.last_clock_sync)
        self.assertIn("acknowledgement", self.sensor("charger_clock_difference").extra_state_attributes["basis"])
