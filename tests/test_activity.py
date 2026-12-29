"""Read-only status, fault timing and registry migration across profiles."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_startup_energy import load_integration

CLIENT, SENSOR, BINARY, VIS = load_integration(include_activity=True)


class ActivityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 6, 0, 5, tzinfo=timezone.utc)
        self.client = CLIENT.OcularEvseClient(Mock(), "00:00:00:00:00:01", "000000", "Test")
        self.client.companion = True
        self.client.offline_confirmed = Mock(return_value=False)
        self.plan = self.client.weekly
        self.plan.online = Mock(return_value=True)
        self.plan.recent = Mock(return_value=True)
        self.plan.options = dict(ocpp_connector="sensor.connector", ocpp_transaction="sensor.tx",
                                 ocpp_control="switch.control", ocpp_pong="sensor.pong")
        self.plan.data = {"week": ((True, 0, 359),) * 7}
        self.states = dict(ocpp_connector="Preparing", ocpp_transaction="0", ocpp_control="off")
        self.plan.value = self.states.get
        self.client._send = AsyncMock()
        self.client.hass.services.async_call = AsyncMock()

    def tearDown(self):
        self.client._send.assert_not_awaited()
        self.client.hass.services.async_call.assert_not_awaited()

    def read(self):
        return SENSOR.activity(self.client, self.now)

    def test_unknown_is_not_unplugged(self):
        self.assertTrue(self.read().connected)
        for connector in ("unavailable", "unknown", "Faulted", "Reserved"):
            self.states["ocpp_connector"] = connector
            self.assertIsNone(self.read().connected)
        self.states["ocpp_connector"] = "Available"
        self.assertFalse(self.read().connected)
        self.plan.recent.return_value = False
        self.assertIsNone(self.read().connected)

    def test_session_ownership_and_solar_handover(self):
        self.states.update(ocpp_connector="Charging", ocpp_transaction="8", ocpp_control="on")
        self.assertEqual(self.read().source, "Manual / external")
        self.plan.options.update(solar_grid="sensor.grid", solar_ev_power="sensor.power",
                                 solar_limit="number.demo_session_current_limit", solar_charger="demo")
        self.client.hass.states.get.return_value = None
        self.plan.data.update(run={"id": "8", "solar": True,
                                   "mapping": self.plan.solar.mapping()}, solar_always=True)
        self.assertEqual(self.read().source, "Overnight")
        self.now += timedelta(hours=10)
        self.plan.solar.target = 8
        self.assertEqual(self.read().source, "Solar")
        self.assertTrue(self.read().expected)
        self.states.update(ocpp_connector="SuspendedEVSE")
        self.plan.solar.target = 0
        self.assertFalse(self.read().expected)
        self.assertEqual(self.read().source, "Idle")
        self.assertTrue(self.read().connected)
        self.plan.solar.target = 6
        self.assertTrue(self.read().expected)

    def test_matching_transaction_on_another_mapping_is_external(self):
        self.states.update(ocpp_connector="Charging", ocpp_transaction="8", ocpp_control="on")
        self.plan.data["run"] = {"id": "8", "control": "switch.control", "source": "sensor.tx"}
        self.assertEqual(self.read().source, "Overnight")
        self.plan.options["ocpp_transaction"] = "sensor.other"
        self.assertEqual(self.read().source, "Manual / external")
        self.plan.data["run"] = {"id": "8", "solar": True, "mapping": {}}
        self.assertEqual(self.read().source, "Manual / external")

    def test_problem_debounce_fault_and_vehicle_pause(self):
        entity = BINARY.ActivityIndicator(self.client, "charging_problem")
        with patch.object(BINARY.dt_util, "now", return_value=self.now), patch.object(
                BINARY, "monotonic", side_effect=[10, 129, 130, 131]):
            for expected in (False, False, True):
                entity._evaluate()
                self.assertEqual(entity.is_on, expected)
            self.states.update(ocpp_connector="SuspendedEV")
            entity._evaluate()
            self.assertFalse(entity.is_on)
            self.states.update(ocpp_connector="Preparing")
            entity._evaluate()
            self.assertFalse(entity.is_on)
            self.states.update(ocpp_connector="Faulted")
            entity._evaluate()
            self.assertTrue(entity.is_on)
            self.plan.recent.return_value = False
            entity._evaluate()
            self.assertFalse(entity.available)

    def test_stale_meter_is_unknown_during_charge(self):
        self.states.update(ocpp_connector="Charging", ocpp_transaction="7", ocpp_control="on")
        self.plan.options["solar_ev_power"] = "sensor.power"
        meter = SimpleNamespace(state="2", attributes={"unit_of_measurement": "kW"}, last_reported=self.now)
        self.client.hass.states.get.return_value = meter
        self.assertTrue(self.read().drawing)
        meter.state = "0"
        self.assertFalse(self.read().drawing)
        meter.last_reported -= timedelta(seconds=91)
        self.assertIsNone(self.read().drawing)

    def test_offline_uses_actual_charger_schedule(self):
        self.client.offline_confirmed.return_value = True
        sample = dict(raw_plug_state=3, raw_output_state=2, raw_protocol_state=13, power=0, error_bitfield=0)
        self.client.offline_sample = Mock(return_value=sample)
        self.assertTrue(self.read().connected)
        self.assertIsNone(self.read().expected)
        state = self.client.state
        state.schedule_available = True
        state.offline_schedule = {"day": "enabled"}
        self.assertFalse(self.read().expected)
        state.schedule_enabled_days = (True,) * 7
        self.assertTrue(self.read().expected)
        sample["raw_protocol_state"] = 17
        self.assertFalse(self.read().expected)
        self.client.offline_sample.return_value = None
        self.assertIsNone(self.read().connected)

    async def test_existing_plug_id_and_standalone_freshness(self):
        for companion in (True, False):
            self.client.companion = companion
            added = []
            await BINARY.async_setup_entry(None, SimpleNamespace(runtime_data=self.client), added.extend)
            keys = [e._attr_unique_id for e in added]
            self.assertEqual(keys.count(self.client.address + "_plug_connected"), 1)
            self.assertEqual(len(keys), len(set(keys)))
        state = self.client.state
        state.connected = state.authenticated = self.client._fresh_output_state = True
        state.last_ac_status_received = self.now
        state.raw_plug_state, state.raw_output_state, state.raw_protocol_state = 4, 1, 14
        state.power = 1200
        self.assertTrue(self.read().connected)
        self.assertEqual(self.read().source, "Bluetooth")
        state.last_ac_status_received -= timedelta(seconds=91)
        self.assertIsNone(self.read().connected)

    async def test_visibility_is_reversible_and_preserves_user_choices(self):
        def item(key, hidden=None):
            return SimpleNamespace(entity_id=key, unique_id=self.client.address+"_"+key,
                                   platform="ocular_evse", hidden_by=hidden)
        entries = [item("charging"), item("start_current", "user"), item("total_energy"),
                   item("stop_offline"), item("repeated_schedule")]
        registry = Mock()
        registry.async_update_entity.side_effect = lambda k, hidden_by: setattr(
            next(e for e in entries if e.entity_id == k), "hidden_by", hidden_by)
        store = SimpleNamespace(async_load=AsyncMock(return_value={}), async_save=AsyncMock())
        async def apply():
            await VIS.async_apply_visibility(None, SimpleNamespace(entry_id="entry"), self.client)
            store.async_load.return_value = store.async_save.await_args.args[0]
        with patch.object(VIS, "Store", return_value=store), patch.object(
                VIS.er, "async_entries_for_config_entry", return_value=entries), patch.object(
                VIS.er, "async_get", return_value=registry):
            await apply()
            self.assertEqual([e.hidden_by for e in entries],
                             ["integration", "user", None, "integration", "integration"])
            entries[0].hidden_by = None
            await apply()
            self.assertIsNone(entries[0].hidden_by)
            self.client.companion = False
            await apply()
            self.assertEqual([e.hidden_by for e in entries], [None, "user", None, "integration", None])
            self.client.companion = True
            await apply()
            self.assertIsNone(entries[0].hidden_by)
