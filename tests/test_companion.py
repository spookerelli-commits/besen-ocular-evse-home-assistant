"""OCPP companion tests using synthetic packets and local HA stubs."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_startup_energy as harness

CLIENT, SENSOR, P, SETUP = harness.load_integration(include_setup=True)


class CompanionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.hass = Mock()
        self.client = CLIENT.OcularEvseClient(self.hass, "00:00:00:00:00:00", "000000", "Test")
        self.client.companion = True
        self.write = AsyncMock()
        self.client._client = SimpleNamespace(
            is_connected=True, write_gatt_char=self.write, disconnect=AsyncMock()
        )
        self.client._serial = b"TESTSER1"

    async def packet(self, cmd, payload):
        await self.client._process_packet(P.build_packet(b"TESTSER1", "000000", cmd, payload))

    async def test_login_and_heartbeat_only_query_mode_once(self):
        await self.packet(P.CMD_LOGIN_RESPONSE, b"\x01")
        await self.packet(P.CMD_HEARTBEAT, b"\x01")
        await self.client._initial_sync()
        self.assertEqual([P.packet_parts(c.args[1])[1:] for c in self.write.await_args_list],
                         [(P.CMD_LOGIN_CONFIRM, b"\x01"), (0x820C, b"\xed\x00"),
                          (P.CMD_HEARTBEAT_RESPONSE, b"\x01")])
        self.assertGreater(self.client._next_mode_query, CLIENT.time.monotonic())
        self.client._request_clock_sync("test")
        self.assertFalse(self.client._clock_sync_pending)

    async def test_no_controls_at_transport(self):
        for cmd, data in [(P.CMD_MODE, b"\xfd\x55"), (P.CMD_MODE, b"\xfd\xaa"),
                          (P.CMD_SET_TIME, b""), (P.CMD_SET_GET_OUTPUT_CURRENT, b""),
                          (P.CMD_SET_GET_REPEATED_SCHEDULE, b""),
                          (P.CMD_CHARGE_START, b""), (P.CMD_CHARGE_STOP, b""),
                          (0xffff, b"")]:
            with self.assertRaisesRegex(RuntimeError, "blocked"):
                await self.client._send(cmd, data)
        self.write.assert_not_awaited()

    async def test_mode_requires_fresh_authenticated_reply(self):
        sensor = SENSOR.ChargerMode(self.client)
        await self.packet(0x020C, b"\xaa")
        self.client.state.authenticated = True
        for bad in (b"\x01", b"\x00", b"\xaa\x00"):
            await self.packet(0x020C, bad)
            self.assertIsNone(sensor.native_value)
        for payload, mode in [(b"\xaa", "online"), (b"\x55", "offline")]:
            await self.packet(0x020C, payload)
            self.assertEqual(sensor.native_value, mode)
        self.client.state.mode_received_at -= timedelta(seconds=91)
        self.assertIsNone(sensor.native_value)
        await self.packet(0x020C, b"\xaa")
        await self.client._disconnect()
        self.assertIsNone(sensor.native_value)

    async def test_outage_and_recovery_without_ble_or_control(self):
        sensor = SENSOR.OcppReports(self.client, "sensor.example")
        sensor.hass = self.hass
        self.assertTrue(sensor.available)
        self.hass.states.get.return_value = None
        self.assertEqual(sensor.native_value, "missing")
        for raw, age, status in [("3", 5, "waiting"), ("3", 0, "recent"),
                                 ("20000", 0, "timeout"), ("3", 0, "recent"),
                                 ("3", 90, "stale"), ("unavailable", 0, "no_data"),
                                 ("unknown", 0, "no_data"), ("nan", 0, "invalid"),
                                 ("3", 0, "recent")]:
            self.hass.states.get.return_value = SimpleNamespace(
                state=raw, attributes={"unit_of_measurement": "ms"},
                last_reported=datetime.now(timezone.utc) - timedelta(seconds=age))
            self.assertEqual(sensor.native_value, status)
        self.write.assert_not_awaited()

    async def test_pong_threshold_units_and_age(self):
        sensor = SENSOR.OcppReports(self.client, "sensor.example", 5)
        sensor.hass = self.hass
        for raw, unit, age, status in [
            ("4999", "ms", 0, "recent"), ("5000", "ms", 0, "timeout"),
            ("5.1", "s", 0, "timeout"), ("0.03", "s", 0, "recent"),
            ("5000", "ms", 90, "stale"), ("0", "W", 0, "invalid"),
            ("12", None, 0, "invalid"), ("1", "ms", -10, "invalid"),
        ]:
            with self.subTest(raw=raw, unit=unit, age=age):
                self.hass.states.get.return_value = SimpleNamespace(
                    state=raw, attributes={"unit_of_measurement": unit},
                    last_reported=datetime.now(timezone.utc) - timedelta(seconds=age),
                )
                self.assertEqual(sensor.native_value, status)
        self.write.assert_not_awaited()

    @staticmethod
    def ac(charging=True, watts=None):
        data = bytearray(40)
        data[3:5] = (600 if charging else 0).to_bytes(2, "big")
        power = (1440 if charging else 0) if watts is None else watts
        data[5:9] = power.to_bytes(4, "big")
        data[18:21] = bytes((4, 1 if charging else 2, 14 if charging else 15))
        return bytes(data)

    async def ready(self, replies):
        self.simulate(replies)
        await self.packet(0x020C, b"\x55")
        await self.packet(0x000D, self.ac())

    async def test_policy_query_and_selectors(self):
        self.simulate([])
        await self.packet(0x020C, b"\xaa")
        self.client._next_mode_query = float("inf")
        self.client._send = AsyncMock()
        await self.client._poll_companion()
        self.client._send.assert_awaited_once_with(0x810D, b"\x02\x00")
        policy = SENSOR.StartPolicy(self.client)
        for selector, label in enumerate(("App and button", "App only", "Automatic")):
            await self.packet(0x010D, bytes((2, selector, 0, 4)))
            self.assertEqual(policy.native_value, label)
        self.client.state.policy_received_at -= timedelta(seconds=91)
        for bad in (b"\x01\x00\x00\x04", b"\x02", b"\x02\xff\x00\x04"):
            await self.packet(0x010D, bad)
            self.assertIsNone(policy.native_value)

    async def test_no_start_or_policy_write_and_no_unarmed_stop(self):
        await self.ready([])
        for cmd, data in [(0x810D, b"\x01\x02"), (0x8007, b""),
                          (0x8008, P.charge_stop_payload("Test"))]:
            for manual in (False, True):
                with self.assertRaises(RuntimeError):
                    await self.client._send(cmd, data, manual=manual)
        self.write.assert_not_awaited()

    async def test_offline_poll_and_expiration(self):
        await self.ready([self.ac()])
        self.client._next_policy_query = self.client._next_mode_query = float("inf")
        await self.client._poll_companion()
        await self.client._poll_companion()
        self.assertEqual(self.sent, [(0x800D, b"")])
        sensor = SENSOR.OfflineOutput(self.client)
        self.assertEqual(sensor.native_value, "Charging")
        self.assertEqual(sensor.extra_state_attributes["l1_current_a"], 6)
        self.assertEqual(sensor.extra_state_attributes["power_w"], 1440)
        self.client.state.offline_ac["received_at"] -= timedelta(seconds=46)
        self.assertIsNone(sensor.native_value)
        self.assertEqual(sensor.extra_state_attributes, {})
        with self.assertRaises(RuntimeError):
            await self.client.stop_offline()
        await self.packet(0x020C, b"\xaa")
        await self.packet(0x000D, self.ac())
        self.assertFalse(sensor.available)
        await self.packet(0x020C, b"\x55")
        self.assertIsNone(sensor.native_value)

    async def test_pending_poll_cannot_authorize_stop(self):
        await self.ready([b"\xaa"])
        self.client._poll_pending[P.CMD_MODE_RESPONSE] = CLIENT.time.monotonic() + 5
        task = asyncio.create_task(self.client.stop_offline())
        await asyncio.sleep(0)
        self.write.assert_not_awaited()
        await self.packet(0x020C, b"\x55")
        with self.assertRaisesRegex(RuntimeError, "no longer reports Offline"):
            await task
        self.assertEqual(self.sent, [(0x820C, b"\xed\x00")])

    async def test_expired_mode_or_disconnect_blocks_stop_and_clears_samples(self):
        await self.ready([])
        await self.packet(0x010D, b"\x02\x02\x00\x04")
        self.client.state.mode_received_at -= timedelta(seconds=91)
        self.assertFalse(self.client.offline_charging())
        with self.assertRaises(RuntimeError):
            await self.client.stop_offline()
        await self.client._disconnect()
        self.assertIsNone(self.client.state.start_policy)
        self.assertIsNone(self.client.state.offline_ac)
        self.write.assert_not_awaited()

    async def test_stop_exact_sequence_and_cooldown(self):
        await self.ready([b"\x55", self.ac(), b"\x01\x01\x00", self.ac(False)])
        await self.client.stop_offline()
        self.assertEqual(self.sent, [(0x820C, b"\xed\x00"), (0x800D, b""),
                                    (0x8008, P.charge_stop_payload("Test")), (0x800D, b"")])
        self.assertEqual(SENSOR.OfflineOutput(self.client).native_value, "Idle")
        await self.ready([b"\x55", self.ac()])
        with self.assertRaisesRegex(RuntimeError, "cooldown"):
            await self.client.stop_offline()
        self.assertNotIn(0x8008, [cmd for cmd, _ in self.sent])

    async def test_stop_rechecks_mode_output_and_connection(self):
        for replies in ([b"\xaa"], [b"\x55", self.ac(False)], [None]):
            await self.ready(replies)
            with self.assertRaises(RuntimeError):
                await self.client.stop_offline()
            self.assertNotIn(0x8008, [cmd for cmd, _ in self.sent])
            self.assertFalse(self.client._mode_busy)

    async def test_ack_and_nonzero_power_cannot_confirm_stop(self):
        await self.ready([b"\x55", self.ac(), b"\x01\x01\x00", self.ac(),
                          self.ac(False, 100), self.ac(False, 50)])
        with patch.object(asyncio, "sleep", AsyncMock()):
            with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
                await self.client.stop_offline()
        self.assertEqual(sum(cmd == 0x8008 for cmd, _ in self.sent), 1)

    async def test_stop_lost_ack_never_retries(self):
        await self.ready([b"\x55", self.ac(), b"\x01"])
        with patch.object(CLIENT, "MODE_REPLY_SECONDS", 0.01):
            with self.assertRaisesRegex(RuntimeError, "No confirmation"):
                await self.client.stop_offline()
        self.assertEqual(sum(cmd == 0x8008 for cmd, _ in self.sent), 1)
        self.assertFalse(self.client._mode_busy)

    async def test_transition_sync_waits_for_idle_then_runs_once(self):
        schedule = b"\x02" + P.repeated_schedule_payload(60, 30, (True,) * 7)[1:]
        self.simulate([b"\xaa", b"\x01", b"\x55", schedule])
        await self.client.set_companion_mode("offline")
        self.assertTrue(self.client._offline_clock_pending)
        self.client._next_policy_query = self.client._next_ac_query = float("inf")
        await self.packet(0x000D, self.ac())
        await self.client._poll_companion()
        self.assertEqual(len(self.sent), 4)
        await self.packet(0x000D, self.ac(False, 1))
        self.simulate([b"\x55", self.ac(False, 1), b"\x01"])
        local = datetime(2026, 1, 2, 17, 35, 40, tzinfo=timezone(timedelta(hours=10.5)))
        with patch.object(CLIENT.dt_util, "now", return_value=local):
            await self.client._poll_companion()
            await self.client._poll_companion()
        self.assertEqual(self.sent, [(0x820C, P.MODE_QUERY), (0x800D, b""),
                                    (0x8207, bytes([156, 26, 1, 2, 17, 35, 40]))])
        self.assertFalse(self.client._offline_clock_pending)
        self.assertEqual(self.client.state.last_clock_sync_source, "Offline transition")
        self.assertIsNotNone(self.client.state.last_clock_sync)

    async def test_manual_offline_clock_and_source(self):
        await self.ready([b"\x55", self.ac(False), b"\x01"])
        await self.packet(0x000D, self.ac(False))
        await self.client.sync_offline_clock()
        desc = next(d for d in SENSOR.SENSORS if d.key == "last_clock_sync")
        entity = SENSOR.OcularSensor(self.client, desc)
        self.assertEqual(entity.extra_state_attributes["source"], "Manual Offline")
        self.assertEqual(entity.native_value, self.client.state.last_clock_sync)
        self.assertEqual([cmd for cmd, _ in self.sent], [0x820C, 0x800D, 0x8207])

    async def test_clock_source_survives_restart_and_old_storage(self):
        client = self.client
        client.state.last_clock_sync = datetime.now(timezone.utc)
        client.state.last_clock_sync_source = "Offline transition"
        client._save_diagnostics()
        saved = client._diagnostics_store.async_delay_save.call_args.args[0]()
        client._record_store.async_load = AsyncMock(return_value={})
        client._diagnostics_store.async_load = AsyncMock(return_value=saved)
        client.state.last_clock_sync_source = None
        await client.load_charging_records()
        self.assertEqual(client.state.last_clock_sync_source, "Offline transition")
        del saved["last_clock_sync_source"]
        await client.load_charging_records()
        self.assertIsNone(client.state.last_clock_sync_source)
        self.write.assert_not_awaited()

    async def test_no_clock_on_reconnect_or_already_offline(self):
        await self.ready([b"\x55", b"\x02" + P.repeated_schedule_payload(0, 30, (True,) * 7)[1:]])
        await self.client.set_companion_mode("offline")
        self.assertFalse(self.client._offline_clock_pending)
        self.client._offline_clock_pending = True
        await self.client._disconnect()
        self.assertFalse(self.client._offline_clock_pending)
        self.assertNotIn(0x8207, [cmd for cmd, _ in self.sent])

    async def test_clock_blocks_online_charging_stale_and_rejected(self):
        for replies in ([b"\xaa"], [b"\x55", self.ac()], [b"\x55", self.ac(False, 2)]):
            await self.ready(replies)
            await self.packet(0x000D, self.ac(False))
            with self.assertRaises(RuntimeError):
                await self.client.sync_offline_clock()
            self.assertNotIn(0x8207, [cmd for cmd, _ in self.sent])
        await self.ready([b"\x55", self.ac(False), b"\x00"])
        await self.packet(0x000D, self.ac(False))
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            await self.client.sync_offline_clock()
        self.assertIsNone(self.client.state.last_clock_sync)
        self.client.state.offline_ac["received_at"] -= timedelta(seconds=46)
        with self.assertRaises(RuntimeError):
            await self.client.sync_offline_clock()

    async def test_stop_one_watt_idle_requires_zero_current(self):
        await self.ready([b"\x55", self.ac(), b"\x01\x01\x00", self.ac(False, 1)])
        await self.client.stop_offline()
        self.assertTrue(self.client.offline_idle())
        for key in ("l1_current", "l2_current", "l3_current"):
            self.client.state.offline_ac[key] = 0.01
            self.assertFalse(self.client.offline_idle())
            self.client.state.offline_ac[key] = 0
        self.client.state.offline_ac["power"] = 2
        self.assertFalse(self.client.offline_idle())

    def simulate(self, replies):
        self.client.state.connected = self.client.state.authenticated = True
        self.sent = []
        async def respond(uuid, packet, response):
            command, payload = P.packet_parts(packet)[1:]
            self.sent.append((command, payload))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            if reply is None:
                await self.client._disconnect()
                return
            await self.packet(command & 0x7fff, reply)
        self.write.side_effect = respond

    async def test_offline_confirm_and_read_all_days(self):
        schedule = b"\x02" + P.repeated_schedule_records_payload(tuple(
            (i != 3, 60 * i, 75) for i in range(7)))[1:]
        self.simulate([b"\xaa", b"\x01", b"\x55", schedule])
        await self.client.set_companion_mode("offline")
        self.assertEqual(self.sent, [
            (0x820C, b"\xed\x00"), (0x820C, b"\xfd\x55"),
            (0x820C, b"\xed\x00"), (0x810E, b"\x02" + bytes(63)),
        ])
        sensor = SENSOR.ChargerMode(self.client)
        self.assertEqual(sensor.native_value, "offline")
        attrs = sensor.extra_state_attributes
        self.assertIsNotNone(attrs["schedule_read_at"])
        self.assertEqual(list(attrs["weekly_schedule"].values()), [
            "00:00-01:15", "01:00-02:15", "02:00-03:15", "disabled",
            "04:00-05:15", "05:00-06:15", "06:00-07:15"])
        await self.client._disconnect()
        self.assertNotIn("weekly_schedule", sensor.extra_state_attributes)

    @staticmethod
    def unplugged():
        ac = bytearray(CompanionTests.ac(False))
        ac[18:21] = bytes((1, 2, 12))
        return bytes(ac)

    async def load_draft(self):
        if self.client._client is None:
            self.setUp()
        self.old = b"\x02" + P.repeated_schedule_payload(60, 30, (True,) * 7)[1:]
        await self.ready([b"\x55", self.old])
        await self.packet(0x000D, self.unplugged())
        await self.client.edit_offline_schedule()
        self.assertEqual(self.sent, [(P.CMD_MODE, P.MODE_QUERY),
                                     (0x810E, P.repeated_schedule_payload())])
        self.client.stage_schedule_day_enabled(0, False)
        self.client.weekly.store = SimpleNamespace(async_save=AsyncMock())
        await self.client.weekly.apply()
        self.new = P.repeated_schedule_payload(60, 30, (False,) + (True,) * 6)

    async def test_companion_write_requires_echo_and_independent_query(self):
        await self.load_draft()
        self.simulate([b"\x55", self.old, self.unplugged(), self.new, b"\x02" + self.new[1:]])
        await self.client.edit_offline_schedule(apply=True)
        self.assertEqual(self.sent[-2:], [(0x810E, self.new), (0x810E, P.repeated_schedule_payload())])
        self.assertFalse(self.client.state.schedule_draft_dirty)
        self.assertIsNotNone(self.client.state.schedule_last_verified)
        self.assertFalse(self.client.state.schedule_enabled_days[0])

    async def test_companion_write_blocks_changed_mode_disconnect_or_vehicle(self):
        for replies in ([b"\xaa"], [b"\x55", None]):
            await self.load_draft()
            self.simulate(list(replies))
            with self.assertRaises(RuntimeError):
                await self.client.edit_offline_schedule(apply=True)
            self.assertNotIn((0x810E, self.new), self.sent)
            self.assertFalse(self.client._mode_busy)
        await self.load_draft()
        self.simulate([b"\x55", self.old, self.ac(False)])
        with self.assertRaises(RuntimeError):
            await self.client.edit_offline_schedule(apply=True)
        self.assertNotIn((0x810E, self.new), self.sent)

    async def test_companion_mismatch_requires_new_read(self):
        await self.load_draft()
        self.simulate([b"\x55", self.old, self.unplugged(), self.new, self.old])
        with self.assertRaisesRegex(RuntimeError, "not verified"):
            await self.client.edit_offline_schedule(apply=True)
        self.assertEqual(self.sent.count((0x810E, self.new)), 1)
        self.assertIsNone(self.client.state.schedule_last_verified)
        self.assertFalse(self.client.state.schedule_available)
        self.assertFalse(self.client._mode_busy)

    async def online_plan(self):
        self.simulate([])
        await self.packet(0x020C, b"\xaa")
        plan = self.client.weekly
        plan.store = SimpleNamespace(async_save=AsyncMock(), async_load=AsyncMock())
        plan.options = dict(ocpp_control="switch.example", ocpp_connector="sensor.connector",
                            ocpp_transaction="sensor.tx", ocpp_pong="sensor.pong")
        self.values = {"switch.example": "off", "sensor.connector": "Preparing",
                       "sensor.tx": "0", "sensor.pong": "12"}
        self.hass.states.get.side_effect = lambda key: SimpleNamespace(
            state=self.values[key], attributes={"unit_of_measurement": "ms"},
            last_reported=datetime.now(timezone.utc))
        self.hass.services.async_call = AsyncMock()
        self.client.stage_schedule_day_enabled(0, True)
        self.client.stage_schedule_day_time(0, start_minute=1380, stop_minute=60)
        self.monday = datetime(2026, 12, 28, 23, tzinfo=timezone.utc)
        return plan

    async def test_online_uses_committed_week_and_restores_deadline(self):
        plan = await self.online_plan()
        await plan.tick(self.monday)
        self.hass.services.async_call.assert_not_awaited()
        await plan.apply()
        self.client.stage_schedule_day_enabled(0, False)
        await plan.tick(self.monday)
        self.hass.services.async_call.assert_awaited_once_with(
            "switch", "turn_on", {"entity_id": "switch.example"}, blocking=True)
        self.values.update({"sensor.tx": "77", "switch.example": "on"})
        await plan.tick(self.monday + timedelta(seconds=10))
        restored = CLIENT.WeeklyPlan(self.client)
        restored.options = plan.options
        restored.store = plan.store
        restored.store.async_load.return_value = plan.data.copy()
        await restored.load()
        self.assertTrue(self.client.state.schedule_draft_enabled_days[0])
        await restored.tick(self.monday + timedelta(minutes=119))
        self.assertEqual(self.hass.services.async_call.await_count, 1)
        await restored.tick(self.monday + timedelta(hours=2))
        self.hass.services.async_call.assert_awaited_with(
            "switch", "turn_off", {"entity_id": "switch.example"}, blocking=True)
        self.write.assert_not_awaited()

    async def test_offline_sync_does_not_send_draft_or_rewrite_equal_week(self):
        await self.load_draft()
        self.client.stage_schedule_day_enabled(0, True)
        self.simulate([b"\x55", b"\x02" + self.new[1:]])
        await self.client._poll_companion()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.client.weekly.status(), "Bluetooth verified")
        self.assertTrue(self.client.state.schedule_draft_dirty)
        self.assertTrue(self.client.state.schedule_draft_enabled_days[0])
        self.assertFalse(self.client.state.schedule_enabled_days[0])
        self.client.weekly.restore()
        self.assertFalse(self.client.state.schedule_draft_enabled_days[0])

    async def test_start_fail_closed_and_different_transaction_not_stopped(self):
        plan = await self.online_plan()
        await plan.apply()
        for key, bad in [("sensor.pong", "20000"), ("sensor.tx", "8"),
                         ("sensor.connector", "Available"), ("switch.example", "on")]:
            old = self.values[key]
            self.values[key] = bad
            await plan.tick(self.monday)
            self.values[key] = old
        self.client.state.mode_received_at -= timedelta(seconds=91)
        await plan.tick(self.monday)
        self.hass.services.async_call.assert_not_awaited()
        await self.packet(0x020C, b"\xaa")
        await plan.tick(self.monday)
        self.values.update({"sensor.tx": "1", "switch.example": "on"})
        await plan.tick(self.monday + timedelta(seconds=20))
        self.values["sensor.tx"] = "2"
        await plan.tick(self.monday + timedelta(hours=2))
        self.assertEqual(self.hass.services.async_call.await_count, 1)
        self.assertIsNone(plan.data["run"])

    async def test_missing_mapping_and_offline_never_start_ocpp(self):
        plan = await self.online_plan()
        control = plan.options.pop("ocpp_control")
        with self.assertRaisesRegex(ValueError, "OCPP entities"):
            await plan.apply()
        await self.packet(0x020C, b"\x55")
        await plan.apply()
        plan.options["ocpp_control"] = control
        await plan.tick(self.monday)
        self.hass.services.async_call.assert_not_awaited()
        self.assertTrue(plan.pending)

    async def test_mode_change_syncs_saved_week_once(self):
        plan = await self.online_plan()
        await plan.apply()
        await self.packet(0x020C, b"\x55")
        await self.packet(0x000D, self.unplugged())
        original = b"\x02" + P.repeated_schedule_payload(60, 30, (True,) * 7)[1:]
        saved = P.repeated_schedule_records_payload(plan.week)
        self.simulate([b"\x55", original, self.unplugged(), saved, b"\x02" + saved[1:]])
        await self.client._poll_companion()
        self.assertEqual(self.sent.count((0x810E, saved)), 1)
        self.assertFalse(plan.pending)
        self.assertEqual(plan.status(), "Bluetooth verified")
        self.hass.services.async_call.assert_not_awaited()

    async def test_week_boundary_overlap_rejected(self):
        plan = await self.online_plan()
        self.client.stage_schedule_day_enabled(6, True)
        self.client.stage_schedule_day_time(6, start_minute=1380, stop_minute=60)
        self.client.stage_schedule_day_time(0, start_minute=30, stop_minute=90)
        with self.assertRaisesRegex(ValueError, "overlap"):
            await plan.apply()
        plan.store.async_save.assert_not_awaited()

    async def test_already_offline_read_only(self):
        self.simulate([b"\x55", b"\x02" + P.repeated_schedule_payload(60, 30, (True,) * 7)[1:]])
        await self.client.set_companion_mode("offline")
        self.assertEqual(self.sent, [(P.CMD_MODE, P.MODE_QUERY),
                                    (P.CMD_SET_GET_REPEATED_SCHEDULE, P.repeated_schedule_payload())])

    async def test_online_verification_without_schedule(self):
        self.simulate([b"\x55", b"\x01", b"\xaa"])
        await self.client.set_companion_mode("online")
        self.assertEqual([data for _, data in self.sent], [b"\xed\x00", b"\xfd\xaa", b"\xed\x00"])
        self.assertEqual(self.client.state.charger_mode, "online")

    async def test_ack_alone_cannot_confirm(self):
        self.simulate([b"\xaa", b"\x01", b"\xaa"])
        with self.assertRaisesRegex(RuntimeError, "reported online"):
            await self.client.set_companion_mode("offline")
        self.assertEqual(len(self.sent), 3)
        self.assertIsNone(self.client.state.offline_schedule)

    async def test_no_blind_retry_after_write_error_or_disconnect(self):
        for failure in (RuntimeError("transport"), None):
            self.simulate([b"\xaa", failure])
            with self.assertRaises(RuntimeError):
                await self.client.set_companion_mode("offline")
            self.assertFalse(self.client._mode_busy)
            self.assertEqual(len(self.sent), 2)
            self.assertIsNone(self.client.state.charger_mode)

    async def test_invalid_schedule_or_write_echo_never_published(self):
        for reply in (b"\x02", P.repeated_schedule_payload(60, 45, (True,) * 7)):
            self.simulate([b"\x55", reply])
            self.client.state.offline_schedule = {"Mon": "stale"}
            with patch.object(CLIENT, "MODE_REPLY_SECONDS", 0.01):
                with self.assertRaisesRegex(RuntimeError, "schedule"):
                    await self.client.set_companion_mode("offline")
            self.assertIsNone(self.client.state.offline_schedule)
            self.assertEqual(self.client.state.charger_mode, "offline")

    async def test_companion_buttons_opt_in_and_explicit(self):
        buttons = []
        module = harness.load_integration(include_button=True)
        self.client.set_companion_mode = AsyncMock()
        await module.async_setup_entry(self.hass, SimpleNamespace(runtime_data=self.client),
                                       buttons.extend)
        self.assertEqual(len(buttons), 6)
        self.assertTrue(buttons[4].available)
        self.assertFalse(buttons[5].available)
        self.client.weekly.apply = AsyncMock()
        await buttons[5].async_press()
        self.client.weekly.apply.assert_awaited_once_with()
        self.assertFalse(buttons[3]._attr_entity_registry_enabled_default)
        self.assertFalse(buttons[3].available)
        self.client.sync_offline_clock = AsyncMock()
        await buttons[3].async_press()
        self.client.sync_offline_clock.assert_awaited_once_with()
        self.client.set_companion_mode.assert_not_awaited()
        self.assertFalse(buttons[2]._attr_entity_registry_enabled_default)
        self.assertFalse(buttons[2].available)
        self.client.stop_offline = AsyncMock()
        await buttons[2].async_press()
        self.client.stop_offline.assert_awaited_once_with()
        for button, target in zip(buttons[:2], ("offline", "online"), strict=True):
            self.assertFalse(button._attr_entity_registry_enabled_default)
            await button.async_press()
            self.client.set_companion_mode.assert_awaited_with(target)

    async def test_unrelated_response_while_queued_cannot_trigger_write(self):
        self.simulate([b"\xaa"])
        async with self.client._write_lock:
            request = asyncio.create_task(self.client.set_companion_mode("online"))
            await asyncio.sleep(0)
            await self.packet(P.CMD_MODE_RESPONSE, b"\x55")
        await request
        self.assertEqual(self.sent, [(P.CMD_MODE, P.MODE_QUERY)])

    async def test_unexpected_ack_only_reads_mode_back(self):
        for actual, mode in [(b"\xaa", "online"), (b"\x55", "offline")]:
            self.simulate([b"\xaa", b"\x00", actual])
            with self.assertRaisesRegex(RuntimeError, "not acknowledged.*" + mode):
                await self.client.set_companion_mode("offline")
            self.assertEqual(self.sent, [
                (P.CMD_MODE, P.MODE_QUERY), (P.CMD_MODE, P.MODE_WRITES["offline"]),
                (P.CMD_MODE, P.MODE_QUERY),
            ])
            self.assertEqual(self.client.state.charger_mode, mode)
            self.assertFalse(self.client._offline_clock_pending)
            self.assertFalse(self.client._mode_busy)

    async def test_missing_ack_does_not_trigger_retry(self):
        self.simulate([b"\xaa", b""])
        with patch.object(CLIENT, "MODE_REPLY_SECONDS", 0.01):
            with self.assertRaisesRegex(RuntimeError, "ack"):
                await self.client.set_companion_mode("offline")
        self.assertEqual(len(self.sent), 2)
        self.assertIsNone(self.client.state.charger_mode)
        self.assertFalse(self.client._mode_busy)

    async def test_guard_and_concurrent_requests(self):
        with self.assertRaises(RuntimeError):
            await self.client.set_companion_mode("offline")
        self.client.state.authenticated = self.client.state.connected = True
        self.client._mode_busy = True
        await self.client._query_mode()
        with self.assertRaises(RuntimeError):
            await self.client.set_companion_mode("online")
        with self.assertRaises(RuntimeError):
            await self.client._send(P.CMD_MODE, b"\xfd\xaa", manual=True)
        self.client._mode_busy = False
        self.client.companion = False
        with self.assertRaises(RuntimeError):
            await self.client.set_companion_mode("offline")
        self.write.assert_not_awaited()

    async def test_profile_reload_unloads_original_platforms(self):
        entry = SimpleNamespace(entry_id="test", options={"ocpp_companion": True},
                                data={"address": self.client.address, "pin": "000000"})
        self.client.start = self.client.stop = self.client.load_charging_records = AsyncMock()
        entries = self.hass.config_entries
        entries.async_forward_entry_setups = AsyncMock()
        entries.async_unload_platforms = AsyncMock(return_value=True)
        with patch.object(SETUP, "OcularEvseClient", return_value=self.client):
            await SETUP.async_setup_entry(self.hass, entry)
        entries.async_forward_entry_setups.assert_awaited_once_with(entry, ["binary_sensor", "sensor", "button", "time", "switch"])
        sensors = []
        await SENSOR.async_setup_entry(self.hass, entry, sensors.extend)
        self.assertIn("unconfigured", [s.native_value for s in sensors])
        self.assertFalse(any(s._attr_unique_id.endswith("_power") for s in sensors))
        entry.options = {}
        await SETUP.async_unload_entry(self.hass, entry)
        entries.async_unload_platforms.assert_awaited_once_with(entry, ["binary_sensor", "sensor", "button", "time", "switch"])
