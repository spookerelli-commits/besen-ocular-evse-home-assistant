"""Charging control for Ocular EVSE."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.switch import SwitchEntity

from homeassistant.helpers.entity import EntityCategory

from .const import DEVICE_REPEATED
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
            *(OcularScheduleDaySwitch(client, day) for day in range(7)),
            SurplusSolar(client),
            *(SolarDay(client, day) for day in range(7)),
        ])
        return
    async_add_entities((
        OcularChargingSwitch(client),
        OcularScheduleEnabledSwitch(client),
        *(OcularScheduleDaySwitch(client, day) for day in range(7)),
    ))


class OcularChargingSwitch(OcularEntity, SwitchEntity):
    _attr_translation_key = "charging"
    _attr_icon = "mdi:ev-station"

    def __init__(self, client) -> None:
        super().__init__(client, "charging")

    @property
    def is_on(self) -> bool:
        # Protocol state 14 means that the charging session remains active.
        # Output state 2 within it is the EV-requested pause shown by
        # EVSEMaster as "Stop by EV", not a user-issued stop.
        return self.client.state.raw_protocol_state == 14

    async def async_turn_on(self, **kwargs) -> None:
        await self.client.set_charging(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.client.set_charging(False)


class OcularScheduleEnabledSwitch(OcularEntity, SwitchEntity):
    _attr_translation_key = "repeated_schedule"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, client) -> None:
        super().__init__(client, "repeated_schedule", DEVICE_REPEATED)

    @property
    def available(self) -> bool:
        return self.client.companion or (super().available and self.client.state.schedule_available)

    @property
    def is_on(self) -> bool:
        return any(self.client.state.schedule_enabled_days)

    async def async_turn_on(self, **kwargs) -> None:
        await self.client.set_schedule_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.client.set_schedule_enabled(False)


class OcularScheduleDaySwitch(OcularEntity, SwitchEntity):
    _attr_icon = "mdi:calendar-check"

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client, day: int) -> None:
        super().__init__(client, f"schedule_day_{day}", DEVICE_REPEATED)
        self._day = day
        self._attr_translation_key = f"schedule_day_{day}"

    @property
    def available(self) -> bool:
        return self.client.companion or (super().available and self.client.state.schedule_available)

    @property
    def is_on(self) -> bool:
        return self.client.state.schedule_draft_enabled_days[self._day]

    async def async_turn_on(self, **kwargs) -> None:
        await self.client.weekly.edit(self.client.stage_schedule_day_enabled, self._day, True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.client.weekly.edit(self.client.stage_schedule_day_enabled, self._day, False)


class SurplusSolar(OcularEntity, SwitchEntity):
    """Select continuous surplus charging or overnight only."""

    _attr_translation_key = "surplus_solar"
    _attr_icon = "mdi:solar-power"

    def __init__(self, client):
        super().__init__(client, self._attr_translation_key, DEVICE_REPEATED)

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        solar = self.client.weekly.solar
        return solar.draft_always or any(on for on, _, _ in solar.draft)

    async def async_turn_on(self, **kwargs):
        await self.client.weekly.edit(self.client.weekly.solar.stage_always, True)

    async def async_turn_off(self, **kwargs):
        await self.client.weekly.edit(self.client.weekly.solar.stage_always, False)


class SolarDay(OcularEntity, SwitchEntity):
    """Stage a solar day independently of the charger-stored week."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client, day):
        self.day = day
        self._attr_translation_key = f"solar_day_{day}"
        super().__init__(client, self._attr_translation_key, DEVICE_REPEATED)

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.client.weekly.solar.draft[self.day][0]

    async def async_turn_on(self, **kwargs):
        await self.client.weekly.edit(self.client.weekly.solar.stage, self.day, enabled=True)

    async def async_turn_off(self, **kwargs):
        await self.client.weekly.edit(self.client.weekly.solar.stage, self.day, enabled=False)
