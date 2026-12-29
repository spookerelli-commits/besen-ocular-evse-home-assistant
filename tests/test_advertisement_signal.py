"""Advertisement RSSI freshness, source and lifecycle regressions; no HA/BLE I/O."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock, patch

import test_startup_energy as harness

CLIENT, SENSOR, _ = harness.load_integration()


class AdvertisementSignalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1000.0
        self.loop_thread = threading.get_ident()
        self.client = CLIENT.OcularEvseClient(Mock(), "00:00:00:00:00:00", "000000", "Test")
        description = next(d for d in SENSOR.SENSORS if d.key == "advertisement_rssi")
        self.sensor = SENSOR.OcularAdvertisementSignalSensor(self.client, description)
        self.sensor.hass = self.client.hass
        self.removers = []
        self.sensor.async_on_remove = self.removers.append
        self.sensor.async_write_ha_state = Mock(side_effect=self.assert_loop)
        self.cancel_ad, self.cancel_timer = Mock(), Mock()
        self.patchers = [
            patch.object(SENSOR, "time", SimpleNamespace(monotonic=lambda: self.now)),
            patch.object(SENSOR.bluetooth, "async_register_callback", return_value=self.cancel_ad),
            patch.object(SENSOR.bluetooth, "async_last_service_info", return_value=None),
            patch.object(SENSOR.bluetooth, "async_scanner_by_source", return_value=SimpleNamespace(name="Test proxy")),
            patch.object(SENSOR, "async_track_time_interval", return_value=self.cancel_timer),
        ]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)

    def assert_loop(self):
        self.assertEqual(threading.get_ident(), self.loop_thread)

    def info(self, rssi=-65, source="test-source-a", observed=None, address=None):
        return SimpleNamespace(address=address or self.client.address, rssi=rssi,
                               source=source, time=self.now if observed is None else observed)

    async def test_starts_unknown_and_is_available_without_authentication(self):
        self.assertIsNone(self.sensor.native_value)
        self.assertTrue(self.sensor.available)
        attrs = self.sensor.extra_state_attributes
        self.assertTrue(attrs["stale"])
        for key in ("source", "proxy_name", "last_seen", "age_seconds"):
            self.assertIsNone(attrs[key])

    async def test_fresh_advertisements_update_rssi_source_and_history_metadata(self):
        self.sensor._advertisement_received(self.info(), None)
        self.assertEqual(self.sensor.native_value, -65)
        attrs = self.sensor.extra_state_attributes
        self.assertEqual(attrs["source"], "test-source-a")
        self.assertEqual(attrs["proxy_name"], "Test proxy")
        self.assertEqual(attrs["age_seconds"], 0)
        self.assertFalse(attrs["stale"])
        self.assertEqual(self.sensor.entity_description.state_class, "measurement")
        self.assertEqual(self.sensor.entity_description.device_class, "signal_strength")
        self.now += 10
        self.sensor._advertisement_received(self.info(-72, "test-source-b"), None)
        self.assertEqual(self.sensor.native_value, -72)
        self.assertEqual(self.sensor.extra_state_attributes["source"], "test-source-b")
        self.assertEqual(self.sensor._attr_unique_id, self.client.address + "_advertisement_rssi")

    async def test_cache_reads_do_not_refresh_last_seen_and_expire_to_unknown(self):
        info = self.info(observed=990)
        SENSOR.bluetooth.async_last_service_info.return_value = info
        self.sensor._refresh_signal()
        seen = self.sensor.extra_state_attributes["last_seen"]
        self.assertEqual(self.sensor.extra_state_attributes["age_seconds"], 10)
        self.now = 1109
        self.sensor._refresh_signal()
        self.assertEqual(self.sensor.native_value, -65)
        self.assertEqual(self.sensor.extra_state_attributes["last_seen"], seen)
        self.now = 1110
        self.sensor._refresh_signal()
        self.assertIsNone(self.sensor.native_value)
        self.assertTrue(self.sensor.extra_state_attributes["stale"])
        self.assertEqual(self.sensor.extra_state_attributes["age_seconds"], 120)
        self.assertEqual(self.sensor.extra_state_attributes["last_observed_rssi"], -65)
        self.assertEqual(self.sensor.extra_state_attributes["last_seen"], seen)
        self.assertGreaterEqual(self.sensor.async_write_ha_state.call_count, 3)

    async def test_old_replay_is_unknown_until_a_genuinely_new_observation(self):
        self.sensor._advertisement_received(self.info(observed=800), None)
        self.assertIsNone(self.sensor.native_value)
        seen = self.sensor.extra_state_attributes["last_seen"]
        self.assertGreaterEqual((datetime.now(timezone.utc) - datetime.fromisoformat(seen)).total_seconds(), 199)
        self.sensor._advertisement_received(self.info(observed=790, source="older"), None)
        self.assertEqual(self.sensor.extra_state_attributes["source"], "test-source-a")
        self.sensor._advertisement_received(self.info(-55), None)
        self.assertEqual(self.sensor.native_value, -55)
        self.assertFalse(self.sensor.extra_state_attributes["stale"])

    async def test_missing_cache_still_ages_and_wall_clock_changes_do_not_freshen(self):
        self.sensor._advertisement_received(self.info(), None)
        self.now += 121
        with patch.object(SENSOR, "datetime") as clock:
            clock.now.return_value = datetime(2000, 1, 1, tzinfo=timezone.utc)
            self.sensor._refresh_signal()
        self.assertIsNone(self.sensor.native_value)
        self.assertEqual(self.sensor.extra_state_attributes["age_seconds"], 121)

    async def test_ignores_unrelated_and_invalid_observations(self):
        for info in (None, self.info(address="11:11:11:11:11:11"), self.info(rssi=127),
                     self.info(rssi=None), self.info(rssi=True), self.info(observed=float("nan")),
                     self.info(observed=float("inf")), self.info(observed=-1),
                     self.info(observed=2000), self.info(source="")):
            self.assertFalse(self.sensor._accept_observation(info))
        self.assertIsNone(self.sensor.native_value)

    async def test_zero_rssi_and_missing_scanner_name_are_handled(self):
        SENSOR.bluetooth.async_scanner_by_source.return_value = None
        self.sensor._advertisement_received(self.info(rssi=0), None)
        self.assertEqual(self.sensor.native_value, 0)
        self.assertEqual(self.sensor.extra_state_attributes["proxy_name"], "test-source-a")

    async def test_does_not_modify_existing_connection_snapshot(self):
        self.client.state.rssi = -94
        old = self.client.state.rssi_sampled_at = datetime.now(timezone.utc)
        self.sensor._advertisement_received(self.info(-50), None)
        self.assertEqual(self.client.state.rssi, -94)
        self.assertEqual(self.client.state.rssi_sampled_at, old)
        desc = next(d for d in SENSOR.SENSORS if d.key == "rssi")
        self.assertEqual(SENSOR.OcularSensor(self.client, desc).native_value, -94)

    async def test_passive_subscription_timer_and_cleanup_run_on_loop(self):
        await self.sensor.async_added_to_hass()
        call = SENSOR.bluetooth.async_register_callback.call_args
        self.assertEqual(call.args[2], {"address": self.client.address, "connectable": False})
        self.assertIs(call.args[3], SENSOR.bluetooth.BluetoothScanningMode.PASSIVE)
        ad_callback = call.args[1]
        timer = SENSOR.async_track_time_interval.call_args
        self.assertEqual(timer.args[2].total_seconds(), 15)
        for action, args in ((ad_callback, (self.info(), None)),
                             (timer.args[1], (datetime.now(timezone.utc),))):
            if getattr(action, "_hass_callback", False):action(*args)
            else:await asyncio.to_thread(action, *args)
        self.assertEqual(len(self.removers), 3)
        for remove in self.removers:remove()
        self.cancel_ad.assert_called_once_with()
        self.cancel_timer.assert_called_once_with()
        self.assertEqual(self.client._listeners, set())

    async def test_platform_creates_specialised_sensor_additively(self):
        added = []
        await SENSOR.async_setup_entry(None, SimpleNamespace(runtime_data=self.client), added.extend)
        signals = [e for e in added if isinstance(e, SENSOR.OcularAdvertisementSignalSensor)]
        self.assertEqual(len(signals), 1)
        self.assertIsInstance(signals[0], SENSOR.OcularAdvertisementSignalSensor)
        self.assertEqual(len(added), len(SENSOR.SENSORS) + 1)
        self.assertEqual(sum(isinstance(e, SENSOR.ChargingSource) for e in added), 1)
