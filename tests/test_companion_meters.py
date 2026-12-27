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
