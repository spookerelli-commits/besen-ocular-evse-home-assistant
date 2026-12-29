"""Repeated-schedule time controls for Ocular EVSE."""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from homeassistant.components.time import TimeEntity

from homeassistant.helpers.entity import EntityCategory

from .const import DEVICE_REPEATED
from .entity import OcularEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import OcularConfigEntry

PARALLEL_UPDATES = 1


def _schedule_time(start: int, duration: int, is_stop: bool) -> time | None:
    """Return unknown for unusable draft values, without wrapping bad starts."""
    if type(start) is not int or not 0 <= start < 24 * 60:
        return None
    if is_stop:
        if type(duration) is not int or not 1 <= duration <= 24 * 60:
            return None
        start = (start + duration) % (24 * 60)
    return time(hour=start // 60, minute=start % 60)


async def async_setup_entry(
    hass: HomeAssistant, entry: OcularConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    client = entry.runtime_data
    if client.companion:
        async_add_entities([
            SolarTime(client, day, stop) for day in (None, *range(7)) for stop in (False, True)
        ])
    async_add_entities((
        OcularScheduleTime(client, False), OcularScheduleTime(client, True),
        *(OcularDailyScheduleTime(client, day, is_stop) for day in range(7) for is_stop in (False, True)),
    ))


class OcularScheduleTime(OcularEntity, TimeEntity):
    _attr_icon = "mdi:clock-outline"

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client, is_stop: bool) -> None:
        key = "schedule_stop" if is_stop else "schedule_start"
        super().__init__(client, key, DEVICE_REPEATED)
        self._is_stop = is_stop
        self._attr_translation_key = key

    @property
    def available(self) -> bool:
        return self.client.companion or (super().available and self.client.state.schedule_available)

    @property
    def native_value(self) -> time | None:
        return _schedule_time(
            self.client.state.schedule_draft_start_minutes[0],
            self.client.state.schedule_draft_duration_minutes[0],
            self._is_stop,
        )

    async def async_set_value(self, value: time) -> None:
        new_minute = value.hour * 60 + value.minute
        if self._is_stop:
            await self.client.weekly.edit(self.client.stage_schedule_all_days_time, stop_minute=new_minute)
        else:
            await self.client.weekly.edit(self.client.stage_schedule_all_days_time, start_minute=new_minute)


class OcularDailyScheduleTime(OcularEntity, TimeEntity):
    _attr_icon = "mdi:calendar-clock"

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client, day: int, is_stop: bool) -> None:
        key = f"schedule_day_{day}_{'stop' if is_stop else 'start'}"
        super().__init__(client, key, DEVICE_REPEATED)
        self._day = day
        self._is_stop = is_stop
        self._attr_translation_key = key

    @property
    def available(self) -> bool:
        return self.client.companion or (super().available and self.client.state.schedule_available)

    @property
    def native_value(self) -> time | None:
        return _schedule_time(
            self.client.state.schedule_draft_start_minutes[self._day],
            self.client.state.schedule_draft_duration_minutes[self._day],
            self._is_stop,
        )

    async def async_set_value(self, value: time) -> None:
        minute = value.hour * 60 + value.minute
        if self._is_stop:
            await self.client.weekly.edit(self.client.stage_schedule_day_time, self._day, stop_minute=minute)
        else:
            await self.client.weekly.edit(self.client.stage_schedule_day_time, self._day, start_minute=minute)


class SolarTime(OcularEntity, TimeEntity):
    """Local time for a solar window. These values never enter a BLE packet."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client, day, stop):
        self.day = day
        self.stop = stop
        prefix = "solar" if day is None else f"solar_day_{day}"
        self._attr_translation_key = prefix + ("_stop" if stop else "_start")
        super().__init__(client, self._attr_translation_key, DEVICE_REPEATED)

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        _, start, duration = self.client.weekly.solar.draft[self.day or 0]
        return _schedule_time(start, duration, self.stop)

    async def async_set_value(self, value):
        minutes = value.hour * 60 + value.minute
        await self.client.weekly.edit(self.client.weekly.solar.stage, self.day, **{"end" if self.stop else "start": minutes})
