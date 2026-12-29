"""Safe explicit actions for Ocular EVSE."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory

from .const import DEVICE_ONCE_OFF, DEVICE_REPEATED
from .entity import OcularEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import OcularConfigEntry

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: OcularConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    client = entry.runtime_data
    if client.companion:
        async_add_entities([
            CompanionModeButton(client, "offline"), CompanionModeButton(client, "online"),
            OfflineStopButton(client), OfflineClockButton(client),
            WeeklyButton(client, False), WeeklyButton(client, True),
        ])
        return
    async_add_entities((
        OcularActionButton(client, "apply_schedule", client.apply_schedule_draft, DEVICE_REPEATED),
        OcularActionButton(client, "discard_schedule", client.discard_schedule_draft, DEVICE_REPEATED),
        OcularActionButton(client, "refresh_schedule", client.refresh_schedule, DEVICE_REPEATED),
        OcularActionButton(client, "start_once_off", client.start_once_off_charging, DEVICE_ONCE_OFF),
        OcularActionButton(client, "synchronize_time", client.synchronize_time),
    ))


class WeeklyButton(OcularEntity, ButtonEntity):
    def __init__(self, client, apply):
        self._apply = apply
        self._attr_translation_key = "apply_week" if apply else "discard_week"
        super().__init__(client, self._attr_translation_key, DEVICE_REPEATED)

    @property
    def available(self):
        c = self.client
        return not c._mode_busy and not c.weekly.busy and (
            not self._apply or c.weekly.online() or c.offline_confirmed()
        )

    async def async_press(self):
        try:
            if self._apply:
                await self.client.weekly.apply()
            else:
                self.client.weekly.restore()
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err


class CompanionModeButton(OcularEntity, ButtonEntity):
    """Opt-in controls for supervised mode changes."""

    _attr_entity_registry_enabled_default = False
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client, target: str) -> None:
        self._target = target
        self._attr_translation_key = f"set_mode_{target}"
        super().__init__(client, self._attr_translation_key)

    async def async_press(self) -> None:
        try:
            await self.client.set_companion_mode(self._target)
        except BleakError as err:
            raise HomeAssistantError(str(err)) from err


class OfflineClockButton(OcularEntity, ButtonEntity):
    _attr_translation_key = "sync_offline_clock"
    _attr_entity_registry_visible_default = False
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client) -> None:
        super().__init__(client, "sync_offline_clock")

    @property
    def available(self) -> bool:
        return self.client.offline_idle()

    async def async_press(self) -> None:
        try:
            await self.client.sync_offline_clock()
        except (BleakError, TimeoutError) as err:
            raise HomeAssistantError(str(err)) from err


class OfflineStopButton(OcularEntity, ButtonEntity):
    """Only a deliberate button press can issue a companion stop."""

    _attr_translation_key = "stop_offline"
    _attr_entity_registry_visible_default = False
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client) -> None:
        super().__init__(client, "stop_offline")

    @property
    def available(self) -> bool:
        return self.client.offline_charging()

    async def async_press(self) -> None:
        try:
            await self.client.stop_offline()
        except (BleakError, TimeoutError) as err:
            raise HomeAssistantError(f"Check the charger. {err}") from err


class OcularActionButton(OcularEntity, ButtonEntity):
    def __init__(self, client, key, action, device_group="main") -> None:
        super().__init__(client, key, device_group)
        self._attr_translation_key = key
        self._action = action

    async def async_press(self) -> None:
        result = self._action()
        if hasattr(result, "__await__"):
            await result
