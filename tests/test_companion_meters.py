"""Companion measurement and continuity tests with stubbed HA boundaries."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_startup_energy import SENSOR


class MeterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(address="00:00:00:00:00:01")
        self.client.offline_sample.return_value = None
        self.client.weekly.options = {}
        self.client.weekly.online.return_value = True
        self.client.weekly.recent.return_value = True
        self.state = SimpleNamespace(state="3.6", attributes={"unit_of_measurement": "kW"},
                                     last_reported=datetime.now(timezone.utc))
        self.client.hass.states.get.return_value = self.state
        self.power, self.energy, self.pv = SENSOR.companion_meters(
            self.client, {"solar_ev_power": "sensor.circuit", "solar_generation": "sensor.pv"})

    def sample(self, seconds):
        with patch.object(SENSOR.time, "monotonic", return_value=seconds):
            self.energy._sample()

    def test_power_units_mode_and_independent_generation(self):
        self.assertEqual(self.power.native_value, 3600)
        self.state.attributes["unit_of_measurement"] = "W"
        self.assertEqual(self.power.native_value, 3.6)
        self.client.weekly.recent.return_value = False
        self.assertFalse(self.power.available)
        self.assertEqual(self.pv.native_value, 3.6)
        self.client.weekly.online.return_value = False
        self.client.offline_sample.return_value = {"power": 1250}
        self.assertEqual(self.power.native_value, 1250)
        self.assertEqual(self.pv.native_value, 3.6)

    def test_export_is_negative_only_for_grid(self):
        grid, = SENSOR.companion_meters(self.client, {"solar_grid": "sensor.grid"})
        self.state.state = "-2"
        self.assertEqual(grid.native_value, -2000)
        self.assertFalse(self.power.available)
        self.state.last_reported -= timedelta(seconds=46)
        self.assertFalse(grid.available)

    def test_idle_requires_zero_and_consistent_live_ocpp_status(self):
        plan = self.client.weekly
        status = dict(ocpp_connector="Available", ocpp_transaction="0", ocpp_control="off")
        plan.value.side_effect = status.get
        plan.linked.return_value = True
        self.state.last_reported -= timedelta(minutes=10)
        self.assertFalse(self.power.available)
        self.state.state = "0"
        for connector in ("Available", "Preparing"):
            status["ocpp_connector"] = connector
            self.assertEqual(self.power.native_value, 0)
            self.assertEqual(self.power.extra_state_attributes["power_source"], "confirmed_idle")
        for key, value in (("ocpp_connector", "Charging"), ("ocpp_connector", "SuspendedEVSE"),
                           ("ocpp_connector", "Faulted"), ("ocpp_transaction", "1"),
                           ("ocpp_control", "on"), ("ocpp_transaction", "unavailable")):
            with patch.dict(status, {key: value}):
                self.assertFalse(self.power.available)
        self.sample(0)
        self.state.state = "unavailable"
        self.assertFalse(self.power.available)
        self.state.state = "0"
        plan.recent.return_value = False
        self.assertFalse(self.power.available)
        plan.recent.return_value = True
        plan.linked.return_value = False
        self.assertFalse(self.power.available)
        self.assertFalse(self.pv.available)

    def test_energy_publishes_transitions_and_timer_without_ble_chatter(self):
        e = self.energy
        e.async_write_ha_state = Mock()
        with patch.object(SENSOR.time, "monotonic", side_effect=[0, 1, 4, 10, 12]):
            e._refresh()
            e._refresh()
            e._refresh()
            e.async_write_ha_state.assert_called_once()
            e._refresh(datetime.now(timezone.utc))
            self.assertEqual(e.native_value, 0.01)
            self.state.state = "0"
            e._refresh()
        self.assertEqual(e.async_write_ha_state.call_count, 3)
        self.assertEqual(e.native_value, 0.012)

    def test_stale_idle_does_not_override_invalid_meter_or_link_loss(self):
        plan = self.client.weekly
        plan.linked.return_value = True
        plan.value.side_effect = dict(ocpp_connector="Available", ocpp_transaction="0",
                                      ocpp_control="off").get
        self.state.state = "0"
        self.state.last_reported -= timedelta(minutes=2)
        self.state.attributes["unit_of_measurement"] = "kWh"
        self.assertFalse(self.power.available)
        self.state.attributes["unit_of_measurement"] = "W"
        self.assertEqual(self.power.native_value, 0)
        plan.online.return_value = False
        self.assertFalse(self.power.available)
        self.client.offline_sample.return_value = {"power": 850}
        self.assertEqual(self.power.native_value, 850)
        self.assertEqual(self.power.extra_state_attributes["power_source"], "bluetooth")

    def test_bad_readings_never_create_energy(self):
        for value in ("unknown", "unavailable", "-1", "nan", "inf"):
            self.state.state = value
            self.sample(0)
            self.assertIsNone(self.energy.native_value)
        self.state.state = "1"
        self.state.last_reported -= timedelta(seconds=91)
        self.assertFalse(self.power.available)
        self.state.last_reported = datetime.now(timezone.utc)
        self.state.attributes["ocular_meter_output"] = True
        self.assertFalse(self.power.available)

    def test_no_integration_across_modes_or_missing_intervals(self):
        self.sample(0)
        self.sample(10)
        self.assertEqual(self.energy.native_value, 0.01)
        self.sample(50)
        self.client.weekly.online.return_value = False
        self.sample(55)
        self.client.offline_sample.return_value = {"power": 1800}
        self.sample(60)
        self.sample(70)
        self.client.weekly.online.return_value = True
        self.sample(75)
        self.assertEqual(self.energy.native_value, 0.015)
        self.energy._store.async_delay_save.assert_called_once()
        self.assertAlmostEqual(self.energy._snapshot()["kwh"], 0.015)

    async def test_replacement_keeps_identity_and_restarts_baseline(self):
        other = SENSOR.CompanionEnergy(self.client, "sensor.replacement")
        self.assertEqual(other._attr_unique_id, self.energy._attr_unique_id)
        other._store.async_load = AsyncMock(return_value={"kwh": 1.25})
        other.hass = self.client.hass
        other.async_on_remove = Mock()
        await other.async_added_to_hass()
        self.assertEqual(other.native_value, 1.25)
        self.assertEqual(other._attr_state_class, "total_increasing")
        self.assertEqual(list(SENSOR.companion_meters(self.client, {})), [])
