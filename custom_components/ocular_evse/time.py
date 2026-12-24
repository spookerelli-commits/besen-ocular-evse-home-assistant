"""Repeated-schedule time controls for Ocular EVSE."""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from homeassistant.components.time import TimeEntity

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
    async_add_entities((
        OcularScheduleTime(client, False), OcularScheduleTime(client, True),
        *(OcularDailyScheduleTime(client, day, is_stop) for day in range(7) for is_stop in (False, True)),
    ))


class OcularScheduleTime(OcularEntity, TimeEntity):
    _attr_icon = "mdi:clock-outline"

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
            self.client.stage_schedule_all_days_time(stop_minute=new_minute)
        else:
            self.client.stage_schedule_all_days_time(start_minute=new_minute)


class OcularDailyScheduleTime(OcularEntity, TimeEntity):
    _attr_icon = "mdi:calendar-clock"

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
            self.client.stage_schedule_day_time(self._day, stop_minute=minute)
        else:
            self.client.stage_schedule_day_time(self._day, start_minute=minute)
