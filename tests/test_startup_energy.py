"""Exercise real client/packet/entity paths with only HA and BLE boundaries stubbed.

These tests run with the standard library, like the existing suite. They do not
simulate Home Assistant's recorder or statistics engine.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch


@dataclass(frozen=True, kw_only=True)
class SensorDescription:
    key: str
    translation_key: str = ""
    native_unit_of_measurement: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    entity_category: str | None = None


class Entity:
    """Minimal HA entity base; production availability lives in OcularEntity."""


class SensorEntity(Entity):
    pass


def callback(func):
    """Match HA's marker used to dispatch synchronous event-loop callbacks."""
    func._hass_callback = True
    return func


def load_integration(include_time=False, include_setup=False, include_number=False, include_button=False, include_switch=False, include_activity=False):
    """Import full production modules without running integration setup."""
    modules = {}

    def module(name, **attrs):
        value = ModuleType(name)
        value.__dict__.update(attrs)
        modules[name] = value
        return value

    package = module("energy_test_integration")
    package.__path__ = [str(Path(__file__).parents[1] / "custom_components" / "ocular_evse")]
    module("bleak")
    module("bleak.exc", BleakError=RuntimeError)
    module("bleak_retry_connector", BleakClientWithServiceCache=Mock,
           establish_connection=AsyncMock())
    module("homeassistant")
    module("homeassistant.components", bluetooth=Mock())
    module("homeassistant.components.binary_sensor", BinarySensorEntity=type("Binary", (Entity,), {}),
           BinarySensorDeviceClass=SimpleNamespace(PLUG="plug", PROBLEM="problem", CONNECTIVITY="connectivity"))
    module("homeassistant.helpers.entity_registry", async_get=Mock(),
           async_entries_for_config_entry=Mock(return_value=[]),
           RegistryEntryHider=SimpleNamespace(USER="user", INTEGRATION="integration"))
    module("homeassistant.components.button", ButtonEntity=type("ButtonEntity", (Entity,), {}))
    module("homeassistant.components.switch", SwitchEntity=type("SwitchEntity", (Entity,), {}))
    module("homeassistant.components.time", TimeEntity=type("TimeEntity", (Entity,), {}))
    module("homeassistant.components.number", NumberEntity=type("NumberEntity", (Entity,), {}),
           NumberDeviceClass=SimpleNamespace(CURRENT="current"),
           NumberMode=SimpleNamespace(BOX="box"))
    module("homeassistant.components.sensor", SensorEntity=SensorEntity,
           SensorEntityDescription=SensorDescription,
           SensorDeviceClass=SimpleNamespace(**{k: k.lower() for k in
               ("POWER", "ENERGY", "DURATION", "CURRENT", "VOLTAGE", "TEMPERATURE",
                "TIMESTAMP", "SIGNAL_STRENGTH")}),
           SensorStateClass=SimpleNamespace(MEASUREMENT="measurement", TOTAL="total",
                                            TOTAL_INCREASING="total_increasing"))
    units = {name: SimpleNamespace(**{member: member for member in members}) for name, members in {
        "UnitOfElectricCurrent": ["AMPERE"], "UnitOfElectricPotential": ["VOLT"],
        "UnitOfEnergy": ["KILO_WATT_HOUR"], "UnitOfPower": ["WATT"],
        "UnitOfTemperature": ["CELSIUS"], "UnitOfTime": ["SECONDS"],
    }.items()}
    module("homeassistant.const", **units, SIGNAL_STRENGTH_DECIBELS_MILLIWATT="dBm")
    module("homeassistant.config_entries", ConfigEntry=Mock)
    module("homeassistant.core", HomeAssistant=Mock, callback=callback)

    class ServiceValidationError(RuntimeError):
        def __init__(self, *, translation_domain, translation_key, translation_placeholders=None):
            super().__init__(translation_key)
            self.translation_domain = translation_domain
            self.translation_key = translation_key
            self.translation_placeholders = translation_placeholders

    module("homeassistant.exceptions", HomeAssistantError=RuntimeError, ServiceValidationError=ServiceValidationError)
    module("homeassistant.helpers")
    module("homeassistant.helpers.entity", Entity=Entity,
           EntityCategory=SimpleNamespace(DIAGNOSTIC="diagnostic", CONFIG="config"))
    module("homeassistant.helpers.device_registry", DeviceInfo=dict, async_get=Mock())
    module("homeassistant.helpers.event", async_track_time_change=Mock(),
           async_track_time_interval=Mock(), async_track_state_change_event=Mock())
    module("homeassistant.helpers.storage", Store=Mock(side_effect=lambda *_args: Mock()))
    module("homeassistant.util", dt=SimpleNamespace(now=lambda: datetime.now(timezone.utc)))
    with patch.dict(sys.modules, modules):
        client = importlib.import_module("energy_test_integration.client")
        sensor = importlib.import_module("energy_test_integration.sensor")
        protocol = importlib.import_module("energy_test_integration.protocol")
        time_entities = importlib.import_module("energy_test_integration.time") if include_time else None
        number_entities = importlib.import_module("energy_test_integration.number") if include_number else None
        if include_switch:
            switches = importlib.import_module("energy_test_integration.switch")
        if include_button:
            button = importlib.import_module("energy_test_integration.button")
        if include_activity:
            binary = importlib.import_module("energy_test_integration.binary_sensor")
            visibility = importlib.import_module("energy_test_integration.visibility")
        if include_setup:
            spec = importlib.util.spec_from_file_location(
                "energy_test_integration.setup", Path(package.__path__[0]) / "__init__.py")
            setup = importlib.util.module_from_spec(spec)
            setup.__package__ = package.__name__
            spec.loader.exec_module(setup)

    # Do not leave fake modules behind for other tests or a real HA test suite.
    for name in tuple(sys.modules):
        if name.startswith("energy_test_integration."):
            del sys.modules[name]
    if include_activity:
        return client, sensor, binary, visibility
    if include_switch:
        return switches
    if include_button:
        return button
    if include_setup:
        return client, sensor, protocol, setup
    if include_time:
        return client, sensor, protocol, time_entities
    if include_number:
        return client, sensor, protocol, number_entities
    return client, sensor, protocol


CLIENT, SENSOR, PROTOCOL = load_integration()


class StartupEnergyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = CLIENT.OcularEvseClient(Mock(), "00:00:00:00:00:00", "000000", "Test")
        self.client._send = AsyncMock()
        self.client._schedule_clock_sync_attempt = Mock()
        description = next(d for d in SENSOR.SENSORS if d.key == "total_energy")
        self.sensor = SENSOR.OcularSensor(self.client, description)
        self.published = []
        self.client.add_listener(lambda: self.published.append(
            (self.sensor.available, self.sensor.native_value)))

    async def packet(self, command, data=b"\x01"):
        await self.client._process_packet(
            PROTOCOL.build_packet(b"TESTSER1", "000000", command, data))

    async def ac_status(self, hundredths, command=None):
        data = bytearray(25)
        data[9:13] = hundredths.to_bytes(4, "big")
        await self.packet(command or PROTOCOL.CMD_AC_STATUS, bytes(data))

    async def test_startup_and_login_publish_unknown_until_ac_measurement(self):
        self.assertFalse(self.sensor.available)
        self.assertIsNone(self.sensor.native_value)
        self.client.state.connected = True
        self.client._notify()
        await self.packet(PROTOCOL.CMD_LOGIN_RESPONSE)
        await self.packet(PROTOCOL.CMD_HEARTBEAT)
        self.assertTrue(self.sensor.available)
        self.assertTrue(self.published)
        self.assertTrue(all(value is None for _, value in self.published))
        await self.ac_status(225635)
        self.assertAlmostEqual(self.sensor.native_value, 2256.35)
        self.assertEqual(self.published[-1], (True, self.sensor.native_value))
        self.assertEqual(self.sensor.entity_description.state_class, "total_increasing")

    async def test_heartbeat_authentication_does_not_manufacture_zero(self):
        self.client.state.connected = True
        await self.packet(PROTOCOL.CMD_HEARTBEAT)
        self.assertTrue(self.sensor.available)
        self.assertEqual(self.published, [(True, None)])

    async def test_genuine_zero_is_published_for_both_ac_commands(self):
        for command in (PROTOCOL.CMD_AC_STATUS, PROTOCOL.CMD_AC_STATUS_ALTERNATE):
            with self.subTest(command=command):
                self.setUp()
                await self.ac_status(0, command)
                self.assertEqual(self.published, [(True, 0.0)])

    async def test_reconnect_retains_measured_total_and_reload_starts_unknown(self):
        await self.ac_status(225635)
        self.client.state.connected = self.client.state.authenticated = False
        self.client._notify()
        self.assertFalse(self.sensor.available)
        await self.packet(PROTOCOL.CMD_HEARTBEAT)
        self.assertAlmostEqual(self.sensor.native_value, 2256.35)
        self.assertNotIn(0.0, [value for _, value in self.published])
        self.setUp()  # An integration reload constructs a fresh client and entity.
        await self.packet(PROTOCOL.CMD_LOGIN_RESPONSE)
        self.assertEqual(self.published, [(True, None)])

    async def test_truncated_ac_packet_cannot_replace_unknown_with_zero(self):
        with self.assertRaises(ValueError):
            await self.packet(PROTOCOL.CMD_AC_STATUS, b"\x00")
        self.assertIsNone(self.sensor.native_value)
        self.assertNotIn(0.0, [value for _, value in self.published])
