"""Timer callbacks must use HA's event-loop dispatch contract.

The HA boundary models its documented dispatch: @callback handlers run on the
loop, unmarked synchronous handlers run in an executor. Real client methods,
notifications, storage scheduling and background-task scheduling are exercised.
No HA server, BLE connection or charger writes are involved.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_startup_energy as harness

CLIENT, _, _ = harness.load_integration()


class TimeCallbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.loop_thread = threading.get_ident()
        self.now = datetime(2026, 2, 2, 0, 0, tzinfo=timezone.utc)
        self.hass = Mock()
        self.client = CLIENT.OcularEvseClient(
            self.hass, "00:00:00:00:00:00", "000000", "Test")
        self.registrations = []
        self.tasks = []
        self.notifications = []
        self.saves = []

        def register(_hass, action, **pattern):
            remove = Mock()
            self.registrations.append((action, pattern, remove))
            return remove

        def create_task(coro, name):
            try:
                self.assert_loop()
            except BaseException:
                coro.close()
                raise
            task = asyncio.create_task(coro, name=name)
            self.tasks.append(task)
            return task

        def save(*args):
            self.assert_loop()
            self.saves.append(args)

        def publish():
            self.assert_loop()
            self.notifications.append(self.client.state.clock_sync_status)

        async def idle():
            await asyncio.Event().wait()

        self.hass.async_create_background_task.side_effect = create_task
        self.client._diagnostics_store.async_delay_save.side_effect = save
        self.client.add_listener(publish)
        self.client._run = AsyncMock(side_effect=idle)
        self.client._disconnect = AsyncMock()
        self.client._automatic_clock_sync = AsyncMock()
        self.patchers = [
            patch.object(CLIENT, "async_track_time_change", side_effect=register),
            patch.object(CLIENT.dt_util, "now", side_effect=lambda: self.now),
            patch.object(CLIENT.dt_util, "as_local", side_effect=lambda dt: dt,
                         create=True),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        await self.client.start()

    async def asyncTearDown(self):
        await self.client.stop()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def assert_loop(self):
        self.assertEqual(threading.get_ident(), self.loop_thread,
                         "HA event-loop API called from executor thread")

    async def fire(self, pattern):
        matches = [action for action, registered, _remove in self.registrations
                   if registered == pattern]
        self.assertEqual(len(matches), 1)
        action = matches[0]
        # HA classifies an unmarked synchronous callable as an executor job.
        if getattr(action, "_hass_callback", False):
            action(self.now)
        else:
            await asyncio.to_thread(action, self.now)
        await asyncio.sleep(0)

    async def test_midnight_resets_persists_and_publishes_on_loop(self):
        self.client.state.reconnect_count_date = "2026-02-01"
        self.client.state.reconnect_count = 4
        await self.fire({"hour": 0, "minute": 0, "second": 0})
        self.assertEqual(self.client.state.reconnect_count_date, "2026-02-02")
        self.assertEqual(self.client.state.reconnect_count, 0)
        self.assertEqual(len(self.saves), 1)
        self.assertEqual(self.saves[0][0]()["count"], 0)
        self.assertEqual(len(self.notifications), 1)
        # A duplicate event on the same local date does not republish/persist.
        await self.fire({"hour": 0, "minute": 0, "second": 0})
        self.assertEqual(len(self.saves), 1)
        self.assertEqual(len(self.notifications), 1)

    async def test_midnight_uses_local_date_and_preserves_same_day_count(self):
        self.now = datetime(2026, 2, 2, tzinfo=timezone(timedelta(hours=10)))
        self.client.state.reconnect_count_date = "2026-02-02"
        self.client.state.reconnect_count = 3
        await self.fire({"hour": 0, "minute": 0, "second": 0})
        self.assertEqual(self.client.state.reconnect_count, 3)
        self.assertEqual(self.saves, [])
        self.assertEqual(self.notifications, [])

    async def test_daily_clock_maintenance_publishes_and_creates_task_on_loop(self):
        self.client.state.authenticated = True
        self.client._fresh_output_state = True
        self.client.state.raw_output_state = 2
        self.client.state.last_clock_sync = self.now - timedelta(days=1)
        await self.fire({"minute": 5, "second": 0})
        self.assertTrue(self.client._clock_sync_pending)
        self.assertEqual(self.client.state.clock_sync_reason, "Daily clock maintenance")
        self.assertEqual(len(self.notifications), 1)
        self.client._automatic_clock_sync.assert_awaited_once_with("Daily clock maintenance")

    async def test_offset_change_defers_while_charging_on_loop(self):
        self.now = self.now.replace(tzinfo=timezone(timedelta(hours=1)))
        self.client.state.last_clock_sync = self.now
        self.client.state.authenticated = True
        self.client._fresh_output_state = True
        self.client.state.raw_output_state = 1
        await self.fire({"minute": 5, "second": 0})
        self.assertTrue(self.client._clock_sync_pending)
        self.assertEqual(self.client._last_local_utc_offset, 3600)
        self.assertEqual(self.client.state.clock_sync_reason, "Home Assistant UTC offset changed")
        self.assertEqual(self.client.state.clock_sync_status, "Deferred until charging stops")
        self.assertEqual(len(self.notifications), 1)
        self.client._automatic_clock_sync.assert_not_awaited()
        self.assertIsNone(self.client._clock_sync_task)

    async def test_current_clock_does_not_request_unnecessary_sync(self):
        self.client.state.last_clock_sync = self.now
        await self.fire({"minute": 5, "second": 0})
        self.assertFalse(self.client._clock_sync_pending)
        self.assertEqual(self.notifications, [])
        self.client._automatic_clock_sync.assert_not_awaited()

    async def test_start_is_idempotent_and_stop_removes_both_timers(self):
        await self.client.start()
        self.assertEqual(len(self.registrations), 2)
        await self.client.stop()
        for _action, _pattern, remove in self.registrations:
            remove.assert_called_once_with()
        self.assertIsNone(self.client._remove_midnight_listener)
        self.assertIsNone(self.client._remove_clock_listener)
