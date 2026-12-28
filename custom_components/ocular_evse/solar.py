"""Single-phase OCPP surplus control. No direct station or BLE current writes."""

from __future__ import annotations

import asyncio
import math

DEFAULT_SOLAR = ((False, 480, 600),) * 7
SOLAR_LINKS = ("solar_grid", "solar_ev_power", "solar_limit", "solar_charger")
SOLAR_DEFAULTS = {
    "solar_reserve": 200, "solar_delay": 15, "solar_voltage": 240, "solar_max": 32,
}


def in_window(week, now):
    minute = now.weekday() * 1440 + now.hour * 60 + now.minute
    return any(on and (minute - day * 1440 - start) % 10080 < duration
               for day, (on, start, duration) in enumerate(week))


def watts(state, now, max_age):
    if state is None or not 0 <= (now - state.last_reported).total_seconds() <= max_age:
        return None
    return meter_watts(state)


def meter_watts(state):
    """Validate a power reading separately from its timestamp."""
    unit = state.attributes.get("unit_of_measurement")
    if state.attributes.get("ocular_meter_output") or unit not in ("kW", "W"):
        return None
    try:
        value = float(state.state) * (1000 if unit == "kW" else 1)
    except (ValueError, TypeError, OverflowError):
        return None
    return value if math.isfinite(value) else None


class SolarController:
    def __init__(self, plan):
        self.plan = plan
        self.draft = DEFAULT_SOLAR
        self.draft_always = False
        self.reason = "Disabled"
        self.surplus = None
        self.target = None
        self.reset()
        self.last_request = None
        self.sent_at = 0

    def reset(self):
        self.since = None
        self.last_sample = None
        self.last_grid = None
        self.surplus = None
        self.target = None

    @property
    def week(self):
        return self.plan.data.get("solar", DEFAULT_SOLAR)

    @property
    def enabled(self):
        return self.always or any(row[0] for row in self.week)

    @property
    def always(self):
        return self.plan.data.get("solar_always") is True

    def in_solar_window(self, now):
        return self.always or in_window(self.week, now)

    def stage_always(self, enabled):
        """The master switch selects all-day or off. Keep advanced time fields."""
        self.draft_always = enabled
        self.draft = tuple((False, start, length) for _, start, length in self.draft)
        self.plan.client.state.schedule_draft_dirty = True
        self.plan.client._notify()

    def stage(self, day, *, enabled=None, start=None, end=None):
        if enabled:
            self.draft_always = False
        rows = list(self.draft)
        for i in range(7) if day is None else (day,):
            on, old, length = rows[i]
            first = old if start is None else start
            last = (old + length) % 1440 if end is None else end
            rows[i] = (on if enabled is None else enabled, first, (last - first) % 1440 or 1440)
        self.draft = tuple(rows)
        self.plan.client.state.schedule_draft_dirty = True
        self.plan.client._notify()

    def linked(self):
        opts = self.plan.options
        return (self.plan.linked() and all(str(opts.get(k) or "").strip() for k in SOLAR_LINKS)
                and opts["solar_limit"].startswith("number.")
                and opts["solar_limit"].endswith("_session_current_limit")
                and len({opts[k] for k in ("solar_grid", "solar_ev_power", "ocpp_transaction",
                                            "ocpp_connector", "ocpp_pong")}) == 5)

    def mapping(self):
        opts = self.plan.options
        return {k: opts[k] for k in (*SOLAR_LINKS, "ocpp_control", "ocpp_connector", "ocpp_transaction")}

    def desired(self, now, amps):
        """Use measured net flow. Never count a paused EV's old draw as export."""
        plan = self.plan
        opts = {**SOLAR_DEFAULTS, **plan.options}
        cap = opts["solar_max"]
        voltage = opts["solar_voltage"]
        stamp = now.timestamp()
        if self.last_sample is not None and not 0 <= stamp - self.last_sample <= 35:
            self.reset()
        self.last_sample = stamp
        self.surplus = None
        if not plan.online():
            self.reset()
            self.reason = "Waiting for Online mode"
            return 0
        if in_window(plan.week, now):
            self.reset()
            self.reason = "Overnight"
            return cap
        if not self.in_solar_window(now):
            self.reset()
            self.reason = "Outside windows"
            return 0
        get = plan.client.hass.states.get
        meter = get(opts["solar_grid"])
        grid = watts(meter, now, 45)
        ev = watts(get(opts["solar_ev_power"]), now, 90) if amps else 0
        if grid is None or ev is None or ev < 0:
            self.reset()
            self.reason = "Check power meters"
            return 0
        sample = meter.last_reported.timestamp()
        self.surplus = round(min(ev, amps * voltage) - grid)
        # The watchdog also runs between meter events. A repeated sample
        # cannot qualify a start or move the limit a second time.
        if self.last_grid is not None:
            gap = sample - self.last_grid
            if gap == 0:
                return amps
            if gap < 0 or gap > 35:
                self.since = None
        self.last_grid = sample
        reserve = opts["solar_reserve"]
        allowed = min(cap, (self.surplus - reserve) // voltage)
        if amps:
            self.since = None
            # Grid power already includes the EV. The slower OCPP meter
            # can still describe the previous step, so use signed grid
            # flow for corrections during confirmed charging.
            charging = ev > 0 and plan.value("ocpp_connector") == "Charging"
            if charging and amps >= 6:
                if grid > 0:
                    allowed = min(cap, amps - math.ceil(grid / voltage))
                elif -grid < reserve + voltage:
                    allowed = min(cap, amps)
                elif 0 <= stamp - self.sent_at < 65:
                    allowed = min(cap, amps + 1)
                else:
                    # Without a recent ramp, retain the measured-power
                    # check for increases but never cut while exporting.
                    allowed = min(cap, max(amps, allowed))
            if allowed < 6:
                self.reason = "Insufficient surplus"
                return 0
            self.reason = "Solar"
            if allowed <= amps:
                return allowed
            if not charging:
                self.reason = "Waiting for EV meter"
                return amps
            # Allow half a second of polling jitter. A cached pre-write
            # sample cannot raise the current after a service call.
            requested = (plan.data.get("run") or {}).get("requested", 0)
            if sample - max(self.sent_at, requested) < 14.5:
                return amps
            return amps + 1
        if allowed < 6:
            self.since = None
            self.reason = "Insufficient surplus"
            return 0
        if self.since is None:
            self.since = sample
        delay = opts["solar_delay"]
        if sample - self.since < (14.5 if delay == 15 else delay):
            self.reason = "Qualifying surplus"
            return 0
        self.since = None
        self.reason = "Solar"
        return 6

    async def start(self, now, amps):
        p = self.plan
        # Persist before issuing the one bounded start. Never fall back to switch.turn_on.
        run = {"solar": True, "id": None, "requested": now.timestamp(),
               "mapping": self.mapping(), "initial": amps, "stop": None}
        await p.save(run=run)
        if (not p.online() or not p.recent() or p.client._stop.is_set() or p.client._mode_busy
                or p.value("ocpp_transaction") != "0" or p.value("ocpp_control") != "off"
                or p.value("ocpp_connector") != "Preparing"):
            await p.save(run=None)
            self.reset()
            return
        p.last_event = f"Requested limited start at {amps} A"
        async with asyncio.timeout(20):
            await p.client.hass.services.async_call(
                "ocpp", "start_transaction",
                {"devid": p.options["solar_charger"].strip(), "conn_id": 1, "limit_amps": str(amps)},
                blocking=True,
            )

    async def set_limit(self, run, now, amps):
        p = self.plan
        stamp = now.timestamp()
        if self.last_request == amps and 0 <= stamp - self.sent_at < 60:
            return
        if (p.client._stop.is_set() or p.client._mode_busy or not p.recent()
                or p.client.offline_confirmed() or (amps and not p.online())
                or p.value("ocpp_transaction") != run["id"] or p.value("ocpp_control") != "on"):
            return
        self.last_request, self.sent_at = amps, stamp
        p.last_event = f"Requested {amps} A"
        async with asyncio.timeout(15):
            await p.client.hass.services.async_call(
                "number", "set_value", {"entity_id": p.options["solar_limit"], "value": amps},
                blocking=True,
            )

    async def tick(self, now, run):
        p = self.plan
        if not self.linked() or (run and run["mapping"] != self.mapping()):
            self.reset()
            self.reason = "Check OCPP and solar mappings"
            return
        tx, switch, connector = (p.value(k) for k in ("ocpp_transaction", "ocpp_control", "ocpp_connector"))
        if not p.recent() or p.client._mode_busy or p.client.offline_confirmed():
            self.reset()
            self.reason = "Waiting for OCPP or mode check"
            return
        if not run:
            self.last_request = None
            self.sent_at = 0
            if connector == "Available" and tx == "0" and p.data.get("solar_hold"):
                await p.save(solar_hold=False)
            if p.data.get("solar_hold") or tx != "0" or switch != "off" or connector != "Preparing":
                self.reset()
                self.reason = "Waiting for plug cycle" if p.data.get("solar_hold") else "Waiting for Preparing"
                return
            if p.client.hass.states.get(p.options["solar_limit"]) is None:
                self.reset()
                self.reason = "Missing session current limit"
                return
            self.target = self.desired(now, 0)
            if self.target:
                await self.start(now, self.target)
            return

        if run["id"] is None:
            age = now.timestamp() - run["requested"]
            if not 0 <= age <= 60:
                await p.save(run=None, solar_hold=True)
                self.reset()
                p.last_event = "Start unconfirmed. Check vehicle before reconnecting"
                return
            if not tx.isdecimal() or int(tx) <= 0 or switch != "on":
                return
            run = {**run, "id": tx}
            await p.save(run=run)
            p.last_event = "OCPP session confirmed"

        if tx != run["id"] or switch != "on":
            self.reset()
            if tx == "0" and switch == "off":
                await p.save(run=None, solar_hold=connector != "Available")
                p.last_event = "OCPP session ended"
            elif tx.isdecimal() and int(tx) > 0 and tx != run["id"]:
                await p.save(run=None, solar_hold=True)
                p.last_event = "Transaction changed. Control released"
            return
        if connector not in ("Preparing", "Charging", "SuspendedEV", "SuspendedEVSE"):
            self.reset()
            self.reason = "Check connector"
            return
        limit = p.client.hass.states.get(p.options["solar_limit"])
        if (limit is None or limit.state == "unavailable"
                or limit.attributes.get("unit_of_measurement") != "A"):
            self.reset()
            self.reason = "Session limit unavailable"
            return
        try:
            reported = float(limit.state)
        except (ValueError, TypeError):
            reported = None
        # Until the slider has a value, explicitly establish the start profile.
        valid = reported is not None and math.isfinite(reported) and 0 <= reported <= 32
        amps = int(reported) if valid else run["initial"]
        # OCPP restores the transaction but may forget its session limit.
        # A suspended transaction must qualify again after a restart.
        if not valid and connector == "SuspendedEVSE" and now.timestamp() - run["requested"] >= 75:
            amps = 0
        if self.last_request is not None:
            amps = min(amps, self.last_request)
        if reported == self.last_request and self.last_request is not None:
            # Allow an immediate correction if the device subsequently drifts.
            self.last_request = None
        # OCPP power arrives more slowly than grid samples. Allow one meter
        # interval for a fresh reading after an accepted start/resume.
        elapsed = now.timestamp() - max(run["requested"], self.sent_at)
        power = p.client.hass.states.get(p.options["solar_ev_power"])
        measured = watts(power, now, 90)
        confirmed = (connector == "Charging" and reported == 6
                     and measured is not None and measured > 0
                     and power.last_reported.timestamp() >= max(run["requested"], self.sent_at))
        if (not confirmed and 0 <= elapsed < 75 and p.online() and self.in_solar_window(now)
                and not in_window(p.week, now) and self.last_request != 0
                and (self.last_request == 6 or (not self.sent_at and run["initial"] == 6)
                     or (self.sent_at and reported == 6))):
            meter = p.client.hass.states.get(p.options["solar_grid"])
            grid = watts(meter, now, 45)
            self.since = None
            self.last_grid = meter.last_reported.timestamp() if grid is not None else None
            self.target = 6 if grid is not None and grid <= 0 else 0
            self.surplus = None
            self.reason = "Solar start" if self.target else "Insufficient surplus"
        else:
            self.target = self.desired(now, amps)
        if (self.last_request is not None and valid and reported < self.last_request
                and self.target >= reported and self.target > 0
                and 0 <= now.timestamp() - self.sent_at < 60):
            self.target = self.last_request
            self.reason = "Waiting for limit readback"
            return
        if self.last_request is not None and self.target > self.last_request:
            self.target = self.last_request
            self.reason = "Waiting for limit readback"
        if self.target and self.target > float(limit.attributes.get("max", 32)):
            self.reason = "Check maximum scheduled current"
            self.target = 0
        if reported != self.target or (self.last_request is not None and self.last_request != self.target):
            await self.set_limit(run, now, self.target)
