"""Read-only charging indicators. Never issue a command from an indicator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .solar import in_window, watts


@dataclass(frozen=True)
class Activity:
    connected: bool | None = None
    source: str | None = None
    expected: bool | None = None
    drawing: bool | None = None
    fault: bool = False


def _bluetooth(client, now: datetime) -> Activity:
    state = client.state
    if client.companion:
        sample = client.offline_sample()
        if not sample:
            return Activity()
        plug = sample["raw_plug_state"]
        output = sample["raw_output_state"]
        protocol = sample["raw_protocol_state"]
        errors = sample["error_bitfield"]
        power = sample["power"]
    else:
        stamp = state.last_ac_status_received
        if (not state.connected or not state.authenticated or not client._fresh_output_state
                or not stamp or not 0 <= now.timestamp() - stamp.timestamp() < 90):
            return Activity()
        plug, output = state.raw_plug_state, state.raw_output_state
        protocol, errors, power = state.raw_protocol_state, state.error_bitfield, state.power
    fault = bool(errors or protocol in (0, 1, 2, 3))
    if plug not in (1, 2, 3, 4) or output not in (1, 2):
        return Activity(fault=fault)
    connected = plug != 1
    drawing = output == 1 and power > 1
    # Only use charger readback. HA drafts and OCPP windows may differ.
    scheduled = None
    if state.schedule_available and (not client.companion or state.offline_schedule is not None):
        week = tuple(zip(state.schedule_enabled_days, state.schedule_start_minutes,
                         state.schedule_duration_minutes_by_day, strict=True))
        scheduled = in_window(week, now)
    expected = connected and protocol not in (15, 17) and (output == 1 or scheduled)
    # BLE cannot reliably distinguish button, timer and app starts.
    return Activity(connected, "Bluetooth" if output == 1 else "Idle", expected, drawing, fault)


def activity(client, now: datetime) -> Activity:
    if not client.companion or client.offline_confirmed():
        return _bluetooth(client, now)
    plan = client.weekly
    if not (plan.online() and plan.options.get("ocpp_connector") and plan.recent()):
        return Activity()
    connector = plan.value("ocpp_connector")
    if connector == "Faulted":
        return Activity(fault=True)
    if connector == "Available":
        return Activity(False, "Idle", False, False)
    if connector not in ("Charging", "Preparing", "SuspendedEV", "SuspendedEVSE", "Finishing"):
        return Activity()
    if connector in ("SuspendedEV", "Finishing"):
        return Activity(True, "Idle", False, False)
    if not plan.linked():
        return Activity(connected=True)

    run = plan.data.get("run")
    tx = plan.value("ocpp_transaction")
    if not tx.isdecimal() or plan.value("ocpp_control") not in ("on", "off"):
        return Activity(connected=True)
    owned = bool(run and run.get("id") == tx and tx != "0")
    if owned:
        if run.get("solar"):
            owned = plan.solar.linked() and run.get("mapping") == plan.solar.mapping()
        else:
            owned = (run.get("control") == plan.options["ocpp_control"]
                     and run.get("source") == plan.options["ocpp_transaction"])
    overnight = bool(plan.week and in_window(plan.week, now))
    charging = connector == "Charging"
    source = "Idle"
    if charging:
        if not owned:
            source = "Manual / external"
        elif not run.get("solar") or overnight:
            source = "Overnight"
        else:
            source = "Solar"

    # Never treat a deliberate solar pause or manual transaction as a missed start.
    if tx != "0" and not owned:
        expected = charging
    elif plan.data.get("solar_hold") and not owned:
        expected = False
    else:
        expected = overnight or bool(plan.solar.enabled and (plan.solar.target or 0) > 0)
    drawing = charging
    if charging and (meter := plan.options.get("solar_ev_power")):
        power = watts(client.hass.states.get(meter), now, 90)
        drawing = None if power is None or power < 0 else power > 1
    return Activity(True, source, expected, drawing)
