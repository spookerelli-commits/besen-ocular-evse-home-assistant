"""Synthetic HA states and OCPP service calls for the dual-window scheduler."""

from datetime import datetime, timedelta, timezone, time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

import test_startup_energy as harness

CLIENT, SENSOR, _, TIMES = harness.load_integration(include_time=True)


SWITCHES = harness.load_integration(include_switch=True)


class SolarTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = Mock()
        self.calls = self.hass.services.async_call = AsyncMock()
        self.client = CLIENT.OcularEvseClient(self.hass, "00:00:00:00:00:00", "000000", "Test")
        self.client.companion = True
        self.client._send = AsyncMock()
        self.s = self.client.state
        self.s.connected = self.s.authenticated = True
        self.s.charger_mode = "online"
        self.p = self.client.weekly
        self.p.store = SimpleNamespace(async_save=AsyncMock(), async_load=AsyncMock())
        self.p.options = dict(ocpp_control="switch.ev", ocpp_connector="sensor.connector",
                              ocpp_transaction="sensor.tx", ocpp_pong="sensor.pong",
                              solar_grid="sensor.grid", solar_ev_power="sensor.ev",
                              solar_limit="number.test_session_current_limit", solar_charger="example", solar_delay=30)
        self.values = dict(ev="0", grid="-2000", session="unavailable", connector="Preparing",
                           tx="0", pong="25")
        self.control = "off"
        self.units = dict(grid="W", ev="kW", session="A", pong="ms")
        self.age = {}
        self.hass.states.get.side_effect = self.read
        self.base = datetime(2026, 12, 28, 10, tzinfo=timezone.utc)
        self.now = self.base
        self.s.mode_received_at = datetime.now(timezone.utc)
        for day in range(7):
            self.client.stage_schedule_day_enabled(day, True)
        self.client.stage_schedule_all_days_time(start_minute=0, stop_minute=359)
        self.p.solar.stage(None, enabled=True)
        await self.p.apply()

    def read(self, key):
        name = "session" if key.endswith("_session_current_limit") else key.split(".")[1]
        stamp = datetime.now(timezone.utc) if name == "pong" else self.now
        return SimpleNamespace(state=self.control if key == "switch.ev" else self.values[name],
                               attributes={"unit_of_measurement": self.units.get(name)},
                               last_reported=stamp - timedelta(seconds=self.age.get(name, 0)))

    async def tick(self, seconds):
        self.now = self.base + timedelta(seconds=seconds)
        self.s.mode_received_at = datetime.now(timezone.utc)
        await self.p.tick(self.now)

    async def begin(self):
        for i in (0, 10, 20, 30):
            await self.tick(i)
        self.calls.assert_awaited_once_with(
            "ocpp", "start_transaction", {"devid": "example", "conn_id": 1, "limit_amps": "6"},
            blocking=True)
        self.control = "on"
        self.values.update(tx="42", session="6", ev="1.44", connector="Charging", grid="-560")
        await self.tick(40)
        self.assertEqual(self.p.data["run"]["id"], "42")
        self.calls.reset_mock()

    def limit(self, amps):
        self.calls.assert_awaited_once_with(
            "number", "set_value", {"entity_id": "number.test_session_current_limit", "value": amps}, blocking=True)
        self.calls.reset_mock()

    async def test_summary_distinguishes_charging_pause_and_invalid_meter(self):
        self.now = datetime.now(timezone.utc)
        self.assertEqual(SENSOR.configuration_health(self.client), "Ready")
        await self.begin()
        self.assertEqual(SENSOR.charging_status(self.client), "Charging from solar")
        self.values.update(connector="SuspendedEV")
        self.assertEqual(SENSOR.charging_status(self.client), "Suspended by vehicle")
        self.values.update(grid="unavailable")
        self.assertIn("Grid meter unavailable", SENSOR.configuration_health(self.client))

    async def test_next_start_skips_disabled_days_and_wraps_week(self):
        week = [(True, 0, 359)] + [(False, 0, 359)] * 6
        self.assertEqual(SENSOR.next_start(week, self.base), self.base.replace(hour=0) + timedelta(days=7))
        self.assertIsNone(SENSOR.next_start([], self.base))

    async def test_preparing_waits_for_continuous_export(self):
        for i in range(0, 60, 10):
            self.values["grid"] = "120" if i == 20 else "-2000"
            await self.tick(i)
        self.calls.assert_not_awaited()
        await self.tick(60)
        self.assertEqual(self.calls.await_count, 1)

    async def test_overnight_handover_and_back(self):
        await self.begin()
        await self.tick(8 * 3600)
        self.limit(0)
        self.values.update(session="0", ev="0", connector="SuspendedEVSE", grid="400")
        await self.tick(14 * 3600)
        self.limit(32)
        self.values.update(session="32", connector="Charging")
        await self.tick(14 * 3600 + 359 * 60)
        self.limit(0)
        self.assertEqual(self.p.data["run"]["id"], "42")
        self.client._send.assert_not_awaited()

    async def test_overnight_first_late_plug(self):
        await self.tick(15 * 3600)
        self.calls.assert_awaited_once_with(
            "ocpp", "start_transaction", {"devid": "example", "conn_id": 1, "limit_amps": "32"},
            blocking=True)

    async def test_ramp_then_cloud_then_resume(self):
        await self.begin()
        for i in range(120, 171, 10):
            await self.tick(i)
        self.limit(7)
        self.values.update(session="7", ev="1.68", grid="700")
        await self.tick(180)
        self.limit(0)
        self.values.update(session="0", ev="1.68", grid="-450", connector="SuspendedEVSE")
        for i in range(190, 240, 10):
            await self.tick(i)
        self.calls.assert_not_awaited()
        self.values.update(grid="-2100")
        for i in range(240, 271, 10):
            await self.tick(i)
        self.limit(6)

    async def test_invalid_meter_never_starts(self):
        for val in ["nan", "-inf", "unavailable", "unknown", "3000", "-1639"]:
            self.values["grid"] = val
            for i in (0, 10, 20, 30):
                await self.tick(i)
        self.values["grid"] = "-4"
        self.units["grid"] = "kW"
        self.age["grid"] = 50
        for i in (0, 10, 20, 30):
            await self.tick(i)
        self.calls.assert_not_awaited()

    async def test_stale_ev_power_suspends(self):
        await self.begin()
        self.age["ev"] = 91
        await self.tick(120)
        self.limit(0)

    async def test_external_transaction_not_touched(self):
        await self.begin()
        self.values["tx"] = "98"
        await self.tick(50)
        await self.tick(14 * 3600)
        self.assertIsNone(self.p.data["run"])
        self.calls.assert_not_awaited()

    async def test_rejected_start_no_unlimited_fallback(self):
        self.calls.side_effect = RuntimeError("rejected")
        with self.assertLogs(level="ERROR"):
            for i in range(0, 150, 10):
                await self.tick(i)
        self.assertEqual(self.calls.await_count, 1)
        self.assertTrue(self.p.data["solar_hold"])

    async def test_reconnect_requires_new_plug(self):
        await self.begin()
        self.values.update(tx="0", connector="Finishing")
        self.control = "off"
        await self.tick(50)
        await self.tick(14 * 3600)
        self.calls.assert_not_awaited()
        self.values["connector"] = "Available"
        await self.tick(14 * 3600 + 10)
        self.values["connector"] = "Preparing"
        await self.tick(14 * 3600 + 20)
        self.assertEqual(self.calls.await_count, 1)

    async def test_restart_resumes_only_matching_mapping(self):
        await self.begin()
        old = self.p
        self.p = CLIENT.WeeklyPlan(self.client)
        self.p.options = old.options.copy()
        self.p.store = old.store
        self.p.store.async_load.return_value = old.data.copy()
        await self.p.load()
        self.p.options["solar_limit"] = "number.other"
        await self.tick(8 * 3600)
        self.calls.assert_not_awaited()
        self.p.options = old.options
        await self.tick(8 * 3600 + 10)
        self.limit(0)

    async def test_discard_and_invalid_solar_day(self):
        entity = TIMES.SolarTime(self.client, 0, False)
        await entity.async_set_value(time(18))
        with self.assertRaises(ValueError):
            await self.p.apply()
        self.p.restore()
        self.assertEqual(entity.native_value, time(8))
        self.assertFalse(self.s.schedule_draft_dirty)
        self.p.options.pop("solar_limit")
        with self.assertRaisesRegex(ValueError, "session limit"):
            await self.p.apply()

    async def test_offline_blocks_ocpp(self):
        self.s.charger_mode = "offline"
        for i in (0, 10, 20, 30, 14 * 3600):
            await self.tick(i)
        self.calls.assert_not_awaited()
        self.assertEqual(self.p.week[0], (True, 0, 359))

    async def test_station_maximum_is_never_used(self):
        self.p.options["solar_limit"] = "number.test_maximum_current"
        with self.assertRaisesRegex(ValueError, "session limit"):
            await self.p.apply()
        await self.tick(14 * 3600)
        self.calls.assert_not_awaited()

    async def test_stale_grid_forces_pause_and_blocks_resume(self):
        await self.begin()
        self.age["grid"] = 46
        await self.tick(50)
        self.limit(0)
        self.values["grid"] = "-3000"
        self.values["session"] = "0"
        for i in range(60, 150, 10):
            await self.tick(i)
        self.calls.assert_not_awaited()

    async def test_initial_zero_readback_gets_explicit_limit(self):
        for i in range(0, 40, 10):
            await self.tick(i)
        self.calls.reset_mock()
        self.control = "on"
        self.values.update(tx="42", session="0", connector="SuspendedEVSE")
        await self.tick(40)
        self.limit(6)
        await self.tick(50)
        self.calls.assert_not_awaited()

    async def test_lagging_ev_meter_does_not_reverse_ramp(self):
        await self.begin()
        for i in range(120, 171, 10):
            await self.tick(i)
        self.limit(7)
        self.values.update(session="7", ev="1.44", grid="-320")
        await self.tick(180)
        self.calls.assert_not_awaited()
        self.values["grid"] = "500"
        await self.tick(190)
        self.limit(0)

    async def test_limit_cap_and_priority(self):
        self.p.options["solar_max"] = 16
        self.p.solar.stage(0, start=30, end=600)
        await self.p.apply()
        await self.tick(15 * 3600)
        self.assertEqual(self.calls.await_args.args[2]["limit_amps"], "16")

    async def test_default_delay_requires_new_report_for_start_and_resume(self):
        self.p.options.pop("solar_delay")
        await self.tick(0)
        self.age["grid"] = 15
        await self.tick(15)
        self.calls.assert_not_awaited()
        self.age.clear()
        await self.tick(16)
        self.assertEqual(self.calls.await_args.args[2]["limit_amps"], "6")
        self.calls.reset_mock()
        self.control = "on"
        self.values.update(tx="42", session="6", connector="Charging", grid="400")
        await self.tick(31)
        self.limit(0)
        self.values.update(session="0", connector="SuspendedEVSE", grid="-2400")
        await self.tick(46)
        await self.tick(50)
        self.calls.assert_not_awaited()
        await self.tick(61)
        self.limit(6)
        self.assertEqual(self.p.data["run"]["id"], "42")

    async def test_one_step_per_fresh_report_with_slow_ev_power(self):
        await self.begin()
        self.values.update(grid="-1200")
        await self.tick(45)
        self.limit(7)
        self.values.update(session="7", grid="-960")
        self.age.update(grid=10, ev=10)
        await self.tick(55)
        self.calls.assert_not_awaited()
        self.age.update(grid=0, ev=15)
        await self.tick(60)
        self.limit(8)
        self.values.update(session="8", grid="-720")
        self.age["ev"] = 30
        await self.tick(75)
        self.limit(9)
        self.values.update(session="9", grid="600")
        await self.tick(76)
        self.limit(6)
        self.values.update(session="6", grid="100")
        await self.tick(91)
        self.limit(0)

    async def test_delayed_readback_allows_pause(self):
        await self.begin()
        await self.tick(45)
        self.limit(7)
        await self.tick(55)
        self.calls.assert_not_awaited()
        self.values["grid"] = "800"
        await self.tick(56)
        self.limit(0)

    async def test_gap_restarts_qualification(self):
        self.p.options["solar_delay"] = 15
        await self.tick(0)
        await self.tick(40)
        self.calls.assert_not_awaited()
        await self.tick(55)
        self.assertEqual(self.calls.await_count, 1)

    async def test_grid_listener_runs_and_unsubscribes(self):
        from unittest.mock import patch
        self.p.load = AsyncMock()
        self.p.tick = AsyncMock()
        self.client._runner = False
        self.client._disconnect = AsyncMock()
        with patch.object(CLIENT, "async_track_state_change_event") as listen:
            await self.client.start()
            self.assertEqual(listen.call_args.args[1], ["sensor.grid"])
            await listen.call_args.args[2](None)
            self.p.tick.assert_awaited_once()
            await self.client.stop()
            listen.return_value.assert_called_once_with()

    async def test_no_ramp_without_measured_ev_draw(self):
        await self.begin()
        self.values.update(ev="0", grid="-4600", connector="SuspendedEV")
        await self.tick(120)
        self.calls.assert_not_awaited()

    async def test_recovered_suspension_requires_fresh_surplus(self):
        await self.begin()
        self.p.options["solar_delay"] = 15
        self.p.solar.reset()
        self.values.update(session="unknown", connector="SuspendedEVSE", grid="-2000", ev="0")
        await self.tick(150)
        self.limit(0)
        self.values.update(session="0")
        await self.tick(165)
        self.limit(6)

    async def test_autosave_all_day_priority_and_off(self):
        self.p.options["schedule_autosave"] = True
        master = SWITCHES.SurplusSolar(self.client)
        await master.async_turn_on()
        self.assertTrue(self.p.solar.always)
        self.assertFalse(self.s.schedule_draft_dirty)
        self.now = self.base.replace(hour=20)
        self.assertEqual(self.p.solar.desired(self.now, 0), 0)
        self.assertEqual(self.p.solar.reason, "Qualifying surplus")
        self.assertEqual(self.p.solar.desired(self.base.replace(hour=1), 0), 32)
        self.p.store.async_load.return_value = self.p.data.copy()
        await self.p.load()
        self.assertTrue(master.is_on)
        await master.async_turn_off()
        self.assertFalse(master.is_on)
        self.assertFalse(self.p.solar.enabled)
        self.assertTrue(all(day[0] for day in self.p.week))
        self.calls.assert_not_awaited()
        self.client._send.assert_not_awaited()

    async def test_autosave_common_daily_and_solar_fields(self):
        self.p.options["schedule_autosave"] = True
        await TIMES.OcularScheduleTime(self.client, False).async_set_value(time(1))
        self.assertEqual(self.p.week, ((True, 60, 299),) * 7)
        await TIMES.OcularDailyScheduleTime(self.client, 1, True).async_set_value(time(5))
        self.assertEqual(self.p.week[1], (True, 60, 240))
        await SWITCHES.OcularScheduleDaySwitch(self.client, 0).async_turn_off()
        self.assertFalse(self.p.week[0][0])
        await TIMES.SolarTime(self.client, None, False).async_set_value(time(9))
        await SWITCHES.SolarDay(self.client, 2).async_turn_off()
        self.assertEqual(self.p.solar.week[2], (False, 540, 540))
        self.assertFalse(self.s.schedule_draft_dirty)

    async def test_autosave_rollback_and_transaction_guard(self):
        self.p.options["schedule_autosave"] = True
        saved = self.p.data.copy()
        start = TIMES.OcularDailyScheduleTime(self.client, 1, False)
        with self.assertRaisesRegex(RuntimeError, "different"):
            await start.async_set_value(time(5, 59))
        self.assertEqual(start.native_value, time(0))
        self.assertEqual(self.p.data, saved)
        self.p.store.async_save.side_effect = OSError("full")
        with self.assertRaises(OSError):
            await start.async_set_value(time(1))
        self.assertEqual(start.native_value, time(0))
        self.p.store.async_save.side_effect = None
        await self.begin()
        with self.assertRaisesRegex(RuntimeError, "End the scheduled"):
            await SWITCHES.SurplusSolar(self.client).async_turn_off()
        self.assertTrue(self.p.solar.enabled)
        self.assertFalse(self.s.schedule_draft_dirty)
        self.calls.assert_not_awaited()

    async def test_autosave_serializes_edits(self):
        import asyncio
        self.p.options["schedule_autosave"] = True
        async def delayed_save(data):
            await asyncio.sleep(0)
        self.p.store.async_save.side_effect = delayed_save
        await asyncio.gather(
            SWITCHES.OcularScheduleDaySwitch(self.client, 2).async_turn_off(),
            TIMES.OcularDailyScheduleTime(self.client, 2, False).async_set_value(time(2)),
        )
        self.assertEqual(self.p.week[2], (False, 120, 239))
        self.assertFalse(self.s.schedule_draft_dirty)

    async def test_manual_and_standalone_keep_drafts(self):
        for companion in (True, False):
            self.client.companion = companion
            self.p.options["schedule_autosave"] = not companion
            await SWITCHES.OcularScheduleDaySwitch(self.client, 2).async_turn_off()
            self.assertTrue(self.p.week[2][0])
            self.assertTrue(self.s.schedule_draft_dirty)
            self.p.restore()

    async def test_export_below_reserve_holds_despite_lagging_ev_power(self):
        await self.begin()
        self.values.update(session="8", ev="1.24")
        for i, export in enumerate((192.19, 106.08, 194.40, 0, 439.99, 800)):
            self.values["grid"] = str(-export)
            await self.tick(120 + 15 * i)
            self.assertEqual(self.p.solar.target, 8)
        self.calls.assert_not_awaited()

    async def test_reserve_required_for_increase_not_hold(self):
        await self.begin()
        self.values.update(session="6", ev="1.44", grid="-439.99")
        await self.tick(120)
        self.calls.assert_not_awaited()
        self.values["grid"] = "-440"
        await self.tick(135)
        self.limit(7)
        self.values.update(session="7", grid="-1")
        await self.tick(150)
        self.calls.assert_not_awaited()

    async def test_import_steps_down_to_minimum_without_reserve_penalty(self):
        await self.begin()
        self.values.update(session="8", ev="1.24", grid="240")
        await self.tick(120)
        self.limit(7)
        self.values.update(session="7", grid="0.01")
        await self.tick(135)
        self.limit(6)
        self.values.update(session="6", grid="0.01")
        await self.tick(150)
        self.limit(0)

    async def test_large_import_pauses_and_stale_export_cannot_hold(self):
        await self.begin()
        self.values.update(session="8", ev="1.63", grid="480.1")
        await self.tick(120)
        self.limit(0)
        self.values.update(session="0", grid="-4000", connector="SuspendedEVSE")
        self.age["grid"] = 46
        await self.tick(135)
        self.calls.assert_not_awaited()
