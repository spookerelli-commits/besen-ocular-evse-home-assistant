"""One committed local-time week with mutually exclusive execution paths."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import math

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .solar import SolarController
from .const import CONF_PONG, CONF_PONG_TIMEOUT, DEFAULT_PONG_TIMEOUT

_LOGGER = logging.getLogger(__name__)


def pong_status(hass, source, timeout_ms, started):
    if not source:
        return "unconfigured"
    state = hass.states.get(source)
    if state is None:
        return "missing"
    if state.state in ("unknown", "unavailable"):
        return "no_data"
    try:
        latency = float(state.state)
    except (TypeError, ValueError):
        return "invalid"
    unit = state.attributes.get("unit_of_measurement")
    if unit == "s":
        latency *= 1000
    elif unit != "ms":
        return "invalid"
    now = datetime.now(timezone.utc)
    if not math.isfinite(latency) or latency < 0 or state.last_reported > now:
        return "invalid"
    if (now - state.last_reported).total_seconds() >= 90:
        return "stale"
    if state.last_reported < started:
        return "waiting"
    return "timeout" if latency >= timeout_ms else "recent"


def validate_week(records):
    if len(records) != 7:
        raise ValueError("Expected seven weekdays")
    occupied = set()
    for day, (enabled, start, duration) in enumerate(records):
        if (type(enabled) is not bool or type(start) is not int or type(duration) is not int
                or not 0 <= start < 1440 or not 1 <= duration <= 1440):
            raise ValueError("Invalid weekday or time")
        if not enabled:
            continue
        if duration == 1440:
            raise ValueError("Choose different start and stop times")
        for minute in range(day * 1440 + start, day * 1440 + start + duration):
            slot = minute % 10080
            if slot in occupied:
                raise ValueError("Charging windows overlap")
            occupied.add(slot)
    return tuple(tuple(row) for row in records)


class WeeklyPlan:
    def __init__(self, client):
        self.client = client
        self.options = {}
        key = client.address.replace(":", "").lower()
        self.store = Store(client.hass, 1, f"ocular_evse.{key}_week")
        self.data = {}
        self.started = datetime.now(timezone.utc)
        self.busy = False
        self.edit_lock = asyncio.Lock()
        self.pending = False
        self.offline_status = "Waiting for Offline sync"
        self.last_event = None
        self.remove_timer = None
        self.next_stop = 0
        self.solar = SolarController(self)

    @property
    def week(self):
        return self.data.get("week")

    async def load(self):
        self.data = await self.store.async_load() or {}
        if "solar" in self.data:
            self.data["solar"] = validate_week(self.data["solar"])
        if self.week:
            self.data["week"] = validate_week(self.week)
            self.pending = True
            if self.solar.enabled:
                self.solar.reason = "Waiting for controller"
        self.restore()

    def restore(self):
        self.solar.draft = self.solar.week
        self.solar.draft_always = self.solar.always
        s = self.client.state
        if self.week:
            s.schedule_draft_enabled_days, s.schedule_draft_start_minutes, s.schedule_draft_duration_minutes = zip(*self.week)
            s.schedule_draft_dirty = False
        else:
            self.client._reset_schedule_draft()
        self.client._notify()

    async def save(self, **changes):
        updated = {**self.data, **changes}
        await self.store.async_save(updated)
        self.data = updated

    def online(self):
        s = self.client.state
        return bool(s.authenticated and s.connected and s.charger_mode == "online"
                    and s.mode_received_at and 0 <= (datetime.now(timezone.utc) - s.mode_received_at).total_seconds() < 90)

    def linked(self):
        return all(self.options.get(k) for k in ("ocpp_control", "ocpp_transaction", "ocpp_connector", CONF_PONG))

    def recent(self):
        return pong_status(self.client.hass, self.options.get(CONF_PONG),
                           self.options.get(CONF_PONG_TIMEOUT, DEFAULT_PONG_TIMEOUT) * 1000,
                           self.started) == "recent"

    def status(self):
        if not self.week:
            return "No saved week"
        if self.client.offline_confirmed():
            return self.offline_status
        if not self.online():
            return "Waiting for mode"
        if self.solar.enabled:
            return self.solar.reason
        if not any(row[0] for row in self.week):
            return "OCPP disabled"
        if not self.linked():
            return "Configure OCPP entities"
        return "OCPP scheduled" if self.recent() else "Waiting for OCPP"

    async def edit(self, stage, *args, **kwargs):
        """Serialize edits from separate time and switch platforms."""
        if not self.client.companion or not self.options.get("schedule_autosave"):
            stage(*args, **kwargs)
            return
        async with self.edit_lock:
            if self.busy or self.client._stop.is_set():
                raise HomeAssistantError("Schedule busy. Try again shortly.")
            try:
                stage(*args, **kwargs)
                await self.apply()
            except Exception as err:
                self.restore()
                if isinstance(err, ValueError):
                    raise HomeAssistantError(str(err)) from err
                raise

    async def apply(self):
        c = self.client
        if self.busy or c._mode_busy or not (self.online() or c.offline_confirmed()):
            raise ValueError("Wait for confirmed mode and no pending operations")
        s = c.state
        week = validate_week(tuple(zip(s.schedule_draft_enabled_days, s.schedule_draft_start_minutes,
                                       s.schedule_draft_duration_minutes, strict=True)))
        solar = validate_week(self.solar.draft)
        always = self.solar.draft_always
        active = always or any(row[0] for row in solar)
        if active and not self.solar.linked():
            raise ValueError("Configure charger ID, OCPP entities, session limit ending in _session_current_limit and both power meters")
        if active != self.solar.enabled and self.data.get("run"):
            raise ValueError("End the scheduled transaction before changing solar mode")
        if self.online() and any(row[0] for row in week) and not self.linked():
            raise ValueError("Select this charger's OCPP entities in Configure first")
        self.busy = True
        try:
            await self.save(week=week, solar=solar, solar_always=always)
            self.solar.reset()
            self.solar.reason = "Waiting for controller" if active else "Disabled"
            solar_changed = always != self.solar.draft_always or solar != self.solar.draft
            s.schedule_draft_dirty = solar_changed or week != tuple(zip(
                s.schedule_draft_enabled_days, s.schedule_draft_start_minutes,
                s.schedule_draft_duration_minutes, strict=True
            ))
            self.pending = True
            self.offline_status = "Waiting for unplugged idle charger"
            self.last_event = "Week saved"
        finally:
            self.busy = False
            c._notify()

    def value(self, key):
        state = self.client.hass.states.get(self.options[key])
        return state.state if state else "unavailable"

    async def switch(self, action):
        async with asyncio.timeout(20):
            await self.client.hass.services.async_call(
                "switch", action, {"entity_id": self.options["ocpp_control"]}, blocking=True
            )

    async def tick(self, now):
        if self.busy or not self.week or self.client._stop.is_set():
            return
        self.busy = True
        try:
            await self._tick(now)
        except Exception as err:
            self.last_event = "Schedule action failed. Check vehicle"
            _LOGGER.error("Weekly schedule action failed (%s)", type(err).__name__)
        finally:
            self.busy = False

    async def _tick(self, now):
        run = self.data.get("run")
        if (run and run.get("solar")) or (not run and self.solar.enabled):
            await self.solar.tick(now, run)
            return
        if not self.linked():
            if self.data.get("run"):
                self.last_event = "OCPP mapping missing. Check vehicle"
            return
        stamp = now.timestamp()
        tx = self.value("ocpp_transaction")
        switch = self.value("ocpp_control")
        run = self.data.get("run")
        if run:
            if run["control"] != self.options["ocpp_control"] or run["source"] != self.options["ocpp_transaction"]:
                self.last_event = "OCPP mapping changed. Check vehicle"
                return
            if not run["id"]:
                if stamp - run["requested"] > 60:
                    self.last_event = "Start unconfirmed. Check vehicle"
                    await self.save(run=None)
                elif tx.isdecimal() and int(tx) > 0 and switch == "on":
                    await self.save(run={**run, "id": tx})
                    self.last_event = "OCPP session confirmed"
                return
            if tx.isdecimal() and int(tx) > 0 and tx != run["id"]:
                await self.save(run=None)
                self.last_event = "Transaction changed"
                return
            if tx == "0" and switch == "off" and self.recent():
                await self.save(run=None)
                self.last_event = "OCPP session ended"
                return
            if stamp >= run["stop"] and stamp >= self.next_stop:
                self.last_event = "Stop due. Check vehicle"
                if tx == run["id"] and switch == "on" and not self.client.offline_confirmed():
                    self.next_stop = stamp + 60
                    await self.switch("turn_off")
            return

        enabled, start, duration = self.week[now.weekday()]
        day = now.date().isoformat()
        if (not enabled or now.hour * 60 + now.minute != start or self.data.get("day") == day
                or not self.online() or self.client._mode_busy or not self.recent()
                or tx != "0" or switch != "off" or self.value("ocpp_connector") != "Preparing"):
            return
        stop = (now.replace(second=0, microsecond=0) + timedelta(minutes=duration)).timestamp()
        if stop <= stamp:
            return
        run = {"id": None, "stop": stop, "requested": stamp, "control": self.options["ocpp_control"],
               "source": self.options["ocpp_transaction"]}
        await self.save(day=day, run=run)
        if (not self.online() or not self.recent() or self.client._mode_busy or self.client._stop.is_set()
                or self.value("ocpp_transaction") != "0" or self.value("ocpp_control") != "off"
                or self.value("ocpp_connector") != "Preparing"):
            await self.save(run=None)
            return
        self.last_event = "OCPP start requested"
        await self.switch("turn_on")
