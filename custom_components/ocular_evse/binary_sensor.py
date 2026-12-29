"""Binary sensors for Ocular EVSE."""

from __future__ import annotations

from datetime import timedelta
from time import monotonic
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .activity import activity

from .const import DEVICE_DIAGNOSTICS
from .entity import OcularEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import OcularConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: OcularConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    client = entry.runtime_data
    entities = [
        OcularBluetoothConnected(client), OcularPlugConnected(client),
        ActivityIndicator(client, "charging_expected"),
        ActivityIndicator(client, "charging_problem"),
    ]
    if not client.companion:
        entities.append(OcularProblem(client))
    async_add_entities(entities)


class OcularProblem(OcularEntity, BinarySensorEntity):
    _attr_translation_key = "problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, client) -> None:
        super().__init__(client, "problem", DEVICE_DIAGNOSTICS)

    @property
    def is_on(self) -> bool:
        return self.client.state.error_bitfield != 0


class OcularBluetoothConnected(OcularEntity, BinarySensorEntity):
    _attr_translation_key = "bluetooth_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, client) -> None:
        super().__init__(client, "bluetooth_connected", DEVICE_DIAGNOSTICS)

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.client.state.connected and self.client.state.authenticated


class ActivityIndicator(OcularEntity, BinarySensorEntity):
    """Evaluate status on the HA clock even between Bluetooth packets."""

    def __init__(self, client, key):
        super().__init__(client, key)
        self._attr_translation_key = key
        self._missing_since = None
        self._value = None
        if key == "charging_problem":
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def available(self):
        return self._value is not None

    @property
    def is_on(self):
        return self._value

    async def async_added_to_hass(self):
        self._evaluate()
        self.async_on_remove(self.client.add_listener(self._update))
        self.async_on_remove(async_track_time_interval(self.hass, self._update, timedelta(seconds=10)))

    @callback
    def _update(self, _event=None):
        self._evaluate()
        self.async_write_ha_state()

    def _evaluate(self):
        reading = activity(self.client, dt_util.now())
        if self._attr_translation_key == "plug_connected":
            self._value = reading.connected
        elif self._attr_translation_key == "charging_expected":
            self._value = reading.expected
        elif reading.fault:
            self._missing_since = None
            self._value = True
        elif reading.expected is None or (reading.expected and reading.drawing is None):
            self._missing_since = None
            self._value = None
        elif reading.expected and not reading.drawing:
            now = monotonic()
            if self._missing_since is None:
                self._missing_since = now
            self._value = now - self._missing_since >= 120
        else:
            self._missing_since = None
            self._value = False


class OcularPlugConnected(ActivityIndicator):
    _attr_device_class = BinarySensorDeviceClass.PLUG
    _attr_icon = "mdi:ev-plug-type2"

    def __init__(self, client):
        super().__init__(client, "plug_connected")
