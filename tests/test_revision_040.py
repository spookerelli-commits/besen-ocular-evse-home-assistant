"""Regression coverage for shareable diagnostics and live session identity."""
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_startup_energy as harness


class Release040Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.case = harness.StartupEnergyTests()
        self.case.setUp()
        self.client = self.case.client

    async def test_active_session_id_survives_ev_pause_and_clears_on_end(self):
        description = next(
            sensor for sensor in harness.SENSOR.SENSORS
            if sensor.key == "active_session_id"
        )
        sensor = harness.SENSOR.OcularSensor(self.client, description)
        self.client.state.connected = self.client.state.authenticated = True
        self.assertIsNone(sensor.native_value)
        live = bytearray(74)
        live[1] = 14
        live[2:10] = b"SESSION1"
        await self.case.packet(harness.PROTOCOL.CMD_CHARGE_STATUS, bytes(live))
        self.assertEqual(sensor.native_value, "SESSION1")
        ac = bytearray(25)
        ac[18:21] = bytes((4, 2, 14))
        await self.case.packet(harness.PROTOCOL.CMD_AC_STATUS, bytes(ac))
        self.assertEqual(sensor.native_value, "SESSION1")
        ac[20] = 15
        await self.case.packet(harness.PROTOCOL.CMD_AC_STATUS, bytes(ac))
        self.assertIsNone(sensor.native_value)
        ac[20] = 14
        await self.case.packet(harness.PROTOCOL.CMD_AC_STATUS, bytes(ac))
        self.assertIsNone(sensor.native_value)  # A new session awaits its own ID.

    async def test_diagnostics_returns_cached_allowlisted_data(self):
        package = ModuleType("diagnostics_test_integration")
        package.__path__ = [str(Path(__file__).parents[1] / "custom_components" / "ocular_evse")]
        config = ModuleType("homeassistant.config_entries")
        config.ConfigEntry = Mock
        core = ModuleType("homeassistant.core")
        core.HomeAssistant = Mock
        spec = importlib.util.spec_from_file_location(
            "diagnostics_test_integration.diagnostics",
            Path(package.__path__[0]) / "diagnostics.py",
        )
        module = importlib.util.module_from_spec(spec)
        stubs = {
            package.__name__: package,
            "homeassistant.config_entries": config,
            "homeassistant.core": core,
        }
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(module)
        entry = SimpleNamespace(entry_id="private-entry", data={"pin": "private-pin"})
        state = self.client.state
        state.configured_current = 6
        state.packet_command_counts["0x0107"] = 2
        state.last_charging_record_data = {"raw_payload": "private-payload"}
        state.last_connection_error = "private-error"
        state.charge_id = "private-session"
        entry.runtime_data = self.client
        result = await module.async_get_config_entry_diagnostics(None, entry)
        json_text = json.dumps(result)
        self.assertNotIn("private-", json_text)
        self.assertNotIn(self.client.address, json_text)
        self.assertEqual(result["charging"]["reported_current_limit_a"], 6)
        self.assertEqual(result["connection"]["packet_counts"], {"0x0107": 2})
        result["connection"]["packet_counts"].clear()
        self.assertEqual(state.packet_command_counts, {"0x0107": 2})
        self.client._send.assert_not_awaited()
        self.client.companion = True
        state.charger_mode = "offline"
        state.offline_schedule = {"private-day": "private-times"}
        entry.options = {"ocpp_pong": "sensor.private-source"}
        result = await module.async_get_config_entry_diagnostics(None, entry)
        self.assertEqual(result["companion"]["last_reported_mode"], "offline")
        self.assertTrue(result["companion"]["offline_schedule_cached"])
        self.assertFalse(result["companion"]["offline_sample_fresh"])
        self.assertFalse(result["schedule"]["writes_enabled"])
        self.assertNotIn("private-", json.dumps(result))
        self.assertNotIn("reported_current_limit_a", result["charging"])
        self.client._send.assert_not_awaited()
        del entry.runtime_data
        self.assertEqual(
            await module.async_get_config_entry_diagnostics(None, entry),
            {"loaded": False},
        )


    async def test_availability_logs_only_transitions_after_first_connection(self):
        state = self.client.state
        with self.assertLogs(type(self.client).__module__, level="INFO") as captured:
            self.client._notify()
            state.connected = state.authenticated = True
            self.client._notify()
            state.authenticated = False
            self.client._notify()
            self.client._notify()
            state.authenticated = True
            self.client._notify()
            self.client._stop.set()
            state.connected = state.authenticated = False
            self.client._notify()
        self.assertEqual(len(captured.output), 2)
        self.assertIn("became unavailable", captured.output[0])
        self.assertIn("recovered", captured.output[1])


class ConfigInputTests(unittest.IsolatedAsyncioTestCase):
    def test_meter_selection_checks_units_duplicates_and_feedback(self):
        validate = self.load_flow()._meter_errors
        flow = Mock()
        state = SimpleNamespace(state="10", attributes={"unit_of_measurement": "W"})
        flow.hass.states.get.return_value = state
        inputs = {"solar_grid": "sensor.grid", "solar_ev_power": "sensor.circuit"}
        self.assertEqual(validate(flow, inputs), {})
        self.assertEqual(validate(flow, dict(inputs, solar_generation="sensor.grid")),
                         {"solar_generation": "duplicate_meter"})
        state.attributes["unit_of_measurement"] = "kWh"
        self.assertEqual(validate(flow, inputs)["solar_grid"], "invalid_meter")
        state.attributes.update(unit_of_measurement="kW", ocular_meter_output=True)
        self.assertEqual(validate(flow, inputs)["solar_ev_power"], "invalid_meter")

    def load_flow(self):
        package = ModuleType("config_input_test")
        package.__path__ = [str(Path(__file__).parents[1] / "custom_components" / "ocular_evse")]
        modules = {package.__name__: package}
        for name in ("voluptuous", "homeassistant.components.bluetooth",
                     "homeassistant.config_entries", "homeassistant.const"):
            modules[name] = ModuleType(name)

        class Flow:
            def __init_subclass__(cls, **kwargs):
                super().__init_subclass__()

        modules["homeassistant.components"] = SimpleNamespace(bluetooth=Mock())
        registry = Mock(entities={})
        registry.async_get.return_value = None
        modules["homeassistant.helpers"] = SimpleNamespace(
            entity_registry=SimpleNamespace(async_get=lambda _: registry))
        vol = modules["voluptuous"]
        class Schema(dict):
            def extend(self, values):
                return Schema({**self, **values})
        vol.Schema = Schema
        vol.Required = vol.Optional = lambda key, **kwargs: Mock(schema=key)
        vol.All = vol.Coerce = vol.Range = vol.Length = Mock()
        config = modules["homeassistant.config_entries"]
        config.ConfigFlow = Flow
        config.OptionsFlowWithReload = Flow
        modules["homeassistant.core"] = SimpleNamespace(callback=lambda fn: fn)
        modules["homeassistant.helpers.selector"] = SimpleNamespace(
            EntitySelector=Mock(), EntitySelectorConfig=Mock())
        config.ConfigFlowResult = dict
        modules["homeassistant.components.bluetooth"].BluetoothServiceInfoBleak = Mock
        modules["homeassistant.const"].CONF_ADDRESS = "address"
        spec = importlib.util.spec_from_file_location(
            "config_input_test.config_flow", Path(package.__path__[0]) / "config_flow.py")
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(module)
        return module

    async def test_companion_profile_stored_in_options_before_first_connection(self):
        module = self.load_flow()
        flow = module.OcularEvseConfigFlow()
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = Mock()
        flow.async_create_entry = Mock(side_effect=lambda **data: data)
        profile = {"ocpp_companion": True, "schedule_autosave": True, "ocpp_pong": "sensor.example",
                   "ocpp_pong_timeout": 15, "ocpp_control": "switch.example",
                   "ocpp_transaction": "sensor.tx", "ocpp_connector": "sensor.connector",
                   "solar_charger": "example", "solar_grid": "sensor.grid",
                   "solar_generation": "sensor.pv",
                   "solar_ev_power": "sensor.power", "solar_limit": "number.test_session_current_limit",
                   "solar_max": 16, "solar_reserve": 150, "solar_delay": 60, "solar_voltage": 230}
        flow.hass = Mock()
        flow.hass.states.get.return_value = None
        flow.async_show_form = lambda **kw: kw
        self.assertEqual((await flow.async_step_user())["step_id"], "user")
        await flow.async_step_user({"ocpp_companion": True})
        await flow.async_step_connection({"address": "02:00:00:00:00:ab", "pin": "000000"})
        await flow.async_step_ocpp({"ocpp_pong": profile["ocpp_pong"]})
        await flow.async_step_links(dict(profile, setup_solar=True))
        review = await flow.async_step_solar(profile)
        self.assertEqual(review["step_id"], "review")
        result = await flow.async_step_review({})
        advanced = {k: profile.pop(k) for k in module.GROUPS["advanced"]}
        self.assertEqual(result["options"], profile)
        self.assertTrue(profile.keys().isdisjoint(result["data"]))
        options = flow.async_get_options_flow(None)
        options.async_create_entry = flow.async_create_entry
        options.hass = flow.hass
        options.config_entry = SimpleNamespace(options=profile)
        options.async_show_menu = lambda **kw: kw
        self.assertEqual((await options.async_step_init())["menu_options"], list(module.GROUPS))
        self.assertEqual((await options.async_step_advanced(advanced))["data"], {**profile, **advanced})

    async def test_upgrade_preserves_other_options_and_blocks_active_remap(self):
        m = self.load_flow()
        flow = m.OcularOptionsFlow()
        old = {"ocpp_companion": True, "solar_grid": "sensor.old", "future_option": 7}
        flow.config_entry = SimpleNamespace(options=old)
        flow.hass = Mock()
        flow.hass.states.get.return_value = None
        flow.async_create_entry = flow.async_show_form = lambda **kw: kw
        self.assertEqual((await flow.async_step_scheduling({"schedule_autosave": True}))["data"],
                         dict(old, schedule_autosave=True))
        self.assertEqual((await flow.async_step_meters({}))["data"],
                         {"ocpp_companion": True, "future_option": 7})
        flow.config_entry.runtime_data = Mock()
        flow.config_entry.runtime_data.weekly.data = {"run": {"id": "7"}}
        result = await flow.async_step_meters({"solar_grid": "sensor.new"})
        self.assertEqual(result["errors"], {"base": "active_session"})

    def test_registry_suggestions_only_for_one_charger(self):
        m = self.load_flow()
        reg = m.er.async_get(None)
        for i in ("a", "b"):
            for suffix in ("latency_pong", "transaction_id"):
                key = f"sensor.{i}_{suffix}"
                reg.entities[key] = SimpleNamespace(entity_id=key, platform="ocpp", device_id=i, disabled_by=None)
        reg.async_get.side_effect = reg.entities.get
        self.assertEqual(m._suggest(reg), {})
        self.assertEqual(m._suggest(reg, "sensor.a_latency_pong")["ocpp_transaction"], "sensor.a_transaction_id")
        self.assertEqual(m._link_errors(reg, {"ocpp_pong": "sensor.a_latency_pong",
                         "ocpp_transaction": "sensor.b_transaction_id"}), {"base": "mixed_devices"})

    async def test_invalid_manual_address_never_creates_an_entry(self):
        module = self.load_flow()
        flow = module.OcularEvseConfigFlow()
        flow.async_create_entry = Mock()
        flow.async_show_form = Mock(side_effect=lambda **data: data)
        with patch.object(module, "_schema"):
            result = await flow.async_step_connection({"address": "invalid", "pin": "000000"})
        self.assertEqual(result["errors"], {"address": "invalid_address"})
        flow.async_create_entry.assert_not_called()

    async def test_valid_address_is_normalized_before_duplicate_check(self):
        module = self.load_flow()
        flow = module.OcularEvseConfigFlow()
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = Mock()
        flow.async_create_entry = Mock(side_effect=lambda **data: data)
        flow.async_show_form = lambda **kw: kw
        flow.hass = Mock()
        await flow.async_step_user({"ocpp_companion": False})
        review = await flow.async_step_connection({"address": " 02:00:00:00:00:ab ", "pin": "000000"})
        self.assertEqual(review["step_id"], "review")
        flow.async_set_unique_id.assert_awaited_once_with("02:00:00:00:00:AB")
        flow._abort_if_unique_id_configured.assert_called_once()
        result = await flow.async_step_review({})
        self.assertEqual(result["data"]["address"], "02:00:00:00:00:AB")
