"""Sensors for Ocular EVSE."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import time
from typing import TYPE_CHECKING, Any

from homeassistant.components import bluetooth
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.const import UnitOfElectricCurrent, UnitOfElectricPotential, UnitOfEnergy, UnitOfPower, UnitOfTemperature, UnitOfTime, SIGNAL_STRENGTH_DECIBELS_MILLIWATT
from homeassistant.helpers.entity import EntityCategory

from .const import (
    CONF_PONG, CONF_PONG_TIMEOUT, DEFAULT_PONG_TIMEOUT,
    DEVICE_DIAGNOSTICS, DEVICE_MAIN, DEVICE_REPEATED,
)
from .activity import activity
from .entity import OcularEntity
from .weekly import pong_status
from .solar import meter_watts, watts

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import OcularConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class OcularSensorDescription(SensorEntityDescription):
    state_attr: str
    always_available: bool = False
    source_attr: str | None = None
    device_group: str = DEVICE_MAIN


_AC_MEASUREMENTS = {"power", "total_energy", "l1_voltage", "l1_current", "temperature"}
_SESSION_MEASUREMENTS = {"session_energy", "session_duration", "session_max_current"}

SENSORS = (
    OcularSensorDescription(key="status", translation_key="status", state_attr="status"),
    OcularSensorDescription(key="plug_state", translation_key="plug_state", state_attr="plug_state"),
    OcularSensorDescription(key="output_state", translation_key="output_state", state_attr="output_state"),
    OcularSensorDescription(key="protocol_state", translation_key="protocol_state", state_attr="protocol_state", entity_category=EntityCategory.DIAGNOSTIC, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="raw_plug_state", translation_key="raw_plug_state", state_attr="raw_plug_state", source_attr="raw_plug_state_source", entity_category=EntityCategory.DIAGNOSTIC, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="raw_output_state", translation_key="raw_output_state", state_attr="raw_output_state", source_attr="raw_output_state_source", entity_category=EntityCategory.DIAGNOSTIC, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="raw_protocol_state", translation_key="raw_protocol_state", state_attr="raw_protocol_state", source_attr="raw_protocol_state_source", entity_category=EntityCategory.DIAGNOSTIC, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="power", translation_key="power", state_attr="power", native_unit_of_measurement=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER, state_class=SensorStateClass.MEASUREMENT),
    OcularSensorDescription(key="total_energy", translation_key="total_energy", state_attr="total_energy", native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR, device_class=SensorDeviceClass.ENERGY, state_class=SensorStateClass.TOTAL_INCREASING),
    OcularSensorDescription(key="session_energy", translation_key="session_energy", state_attr="session_energy", native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR, device_class=SensorDeviceClass.ENERGY, state_class=SensorStateClass.TOTAL_INCREASING),
    OcularSensorDescription(key="active_session_id", translation_key="active_session_id", state_attr="active_charge_id"),
    OcularSensorDescription(key="session_duration", translation_key="session_duration", state_attr="session_duration", native_unit_of_measurement=UnitOfTime.SECONDS, device_class=SensorDeviceClass.DURATION, state_class=SensorStateClass.MEASUREMENT),
    OcularSensorDescription(key="session_max_current", translation_key="session_max_current", state_attr="session_max_current", native_unit_of_measurement=UnitOfElectricCurrent.AMPERE, device_class=SensorDeviceClass.CURRENT, state_class=SensorStateClass.MEASUREMENT),
    OcularSensorDescription(key="l1_voltage", translation_key="voltage", state_attr="l1_voltage", native_unit_of_measurement=UnitOfElectricPotential.VOLT, device_class=SensorDeviceClass.VOLTAGE, state_class=SensorStateClass.MEASUREMENT),
    OcularSensorDescription(key="l1_current", translation_key="current", state_attr="l1_current", native_unit_of_measurement=UnitOfElectricCurrent.AMPERE, device_class=SensorDeviceClass.CURRENT, state_class=SensorStateClass.MEASUREMENT),
    OcularSensorDescription(key="temperature", translation_key="temperature", state_attr="temperature", native_unit_of_measurement=UnitOfTemperature.CELSIUS, device_class=SensorDeviceClass.TEMPERATURE, state_class=SensorStateClass.MEASUREMENT),
    OcularSensorDescription(key="errors", translation_key="errors", state_attr="errors", entity_category=EntityCategory.DIAGNOSTIC, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_command_result", translation_key="last_command_result", state_attr="last_command_result", entity_category=EntityCategory.DIAGNOSTIC, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="rssi", translation_key="rssi", state_attr="rssi", native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT, device_class=SensorDeviceClass.SIGNAL_STRENGTH, state_class=SensorStateClass.MEASUREMENT, entity_category=EntityCategory.DIAGNOSTIC, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="advertisement_rssi", translation_key="advertisement_rssi", state_attr="advertisement_rssi", native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT, device_class=SensorDeviceClass.SIGNAL_STRENGTH, state_class=SensorStateClass.MEASUREMENT, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_packet_received", translation_key="last_packet_received", state_attr="last_packet_received", device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_operational_packet_received", translation_key="last_operational_packet_received", state_attr="last_operational_packet_received", device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_packet_type", translation_key="last_packet_type", state_attr="last_packet_type", entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_unknown_packet", translation_key="last_unknown_packet", state_attr="last_unknown_packet", entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="connection_uptime", translation_key="connection_uptime", state_attr="connection_uptime", native_unit_of_measurement=UnitOfTime.SECONDS, device_class=SensorDeviceClass.DURATION, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="reconnect_count", translation_key="reconnect_count", state_attr="reconnect_count", entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_reconnect", translation_key="last_reconnect", state_attr="last_reconnect", device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="integration_health", translation_key="integration_health", state_attr="integration_health", entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="charger_clock_difference", translation_key="charger_clock_difference", state_attr="charger_clock_difference", native_unit_of_measurement=UnitOfTime.SECONDS, state_class=SensorStateClass.MEASUREMENT, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_clock_sync", translation_key="last_clock_sync", state_attr="last_clock_sync", device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="schedule_draft", translation_key="schedule_draft", state_attr="schedule_draft_dirty", entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_REPEATED),
    OcularSensorDescription(key="last_disconnect_reason", translation_key="last_disconnect_reason", state_attr="last_disconnect_reason", entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="last_connection_error", translation_key="last_connection_error", state_attr="last_connection_error", entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_DIAGNOSTICS),
    OcularSensorDescription(key="schedule_last_received", translation_key="schedule_last_received", state_attr="schedule_last_received", device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_REPEATED),
    OcularSensorDescription(key="schedule_last_verified", translation_key="schedule_last_verified", state_attr="schedule_last_verified", device_class=SensorDeviceClass.TIMESTAMP, entity_category=EntityCategory.DIAGNOSTIC, always_available=True, device_group=DEVICE_REPEATED),
    OcularSensorDescription(key="last_charging_record", translation_key="last_charging_record", state_attr="last_charging_record", always_available=True),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: OcularConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    client = entry.runtime_data
    async_add_entities([ChargingSource(client)])
    if client.companion:
        async_add_entities([
            *companion_meters(client, entry.options),
            *(CompanionSummary(client, key) for key in (
                "charging_status", "next_scheduled_charge", "configuration_health")),
            StartPolicy(client), OfflineOutput(client), WeekStatus(client),
            ChargerMode(client),
            OcppReports(
                client, entry.options.get(CONF_PONG),
                entry.options.get(CONF_PONG_TIMEOUT, DEFAULT_PONG_TIMEOUT),
            ),
            *(OcularSensor(client, desc) for desc in SENSORS if desc.key in {
                "schedule_draft", "schedule_last_received", "schedule_last_verified",
                "integration_health", "reconnect_count", "last_packet_received", "last_clock_sync",
                "last_disconnect_reason", "last_connection_error",
            }),
        ])
        return
    async_add_entities(
        OcularAdvertisementSignalSensor(client, description)
        if description.key == "advertisement_rssi" else OcularSensor(client, description)
        for description in SENSORS
    )


def companion_meters(client, options):
    if source := options.get("solar_ev_power"):
        yield CompanionPower(client, source)
        yield CompanionEnergy(client, source)
    if source := options.get("solar_generation"):
        yield CompanionPower(client, source, "companion_generation")
    if source := options.get("solar_grid"):
        yield CompanionPower(client, source, "companion_grid")


class CompanionPower(OcularEntity, SensorEntity):
    """Use the selected meter Online and only fresh AC telemetry Offline."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, client, source, key="companion_power"):
        self.source = source
        self.ev = key in ("companion_power", "companion_energy")
        self._attr_translation_key = key
        super().__init__(client, self._attr_translation_key)

    def _reading(self):
        plan = self.client.weekly
        if self.ev and not (plan.online() and plan.recent()):
            sample = self.client.offline_sample()
            return ("offline", sample.get("power") if sample else None)
        state = self.client.hass.states.get(self.source)
        now = datetime.now(timezone.utc)
        if self._attr_translation_key == "companion_grid":
            return self.source, watts(state, now, 45)
        value = watts(state, now, 90)
        if value is not None and value >= 0:
            return self.source, value
        # OCPP may stop reporting zero after unplugging or before a start.
        # Only retain an actual zero. Never substitute idle for a failed meter.
        if (self.ev and state is not None and state.last_reported < now - timedelta(seconds=90)
                and meter_watts(state) == 0 and plan.linked()
                and plan.value("ocpp_connector") in ("Available", "Preparing")
                and plan.value("ocpp_transaction") == "0" and plan.value("ocpp_control") == "off"):
            return "idle", 0.0
        return self.source, None

    @property
    def extra_state_attributes(self):
        attrs = {"ocular_meter_output": True}
        if self.ev:
            source, value = self._reading()
            attrs["power_source"] = ("unavailable" if value is None else
                                     "confirmed_idle" if source == "idle" else
                                     "bluetooth" if source == "offline" else "selected_meter")
        return attrs

    @property
    def available(self):
        return self._reading()[1] is not None

    @property
    def native_value(self):
        return self._reading()[1]

    async def async_added_to_hass(self):
        sources = [self.source]
        if self.ev:
            self.async_on_remove(self.client.add_listener(self._refresh))
            options = self.client.weekly.options
            sources.extend(options[key] for key in ("ocpp_connector", "ocpp_transaction", "ocpp_control")
                           if options.get(key))
        self.async_on_remove(async_track_state_change_event(self.hass, sources, self._refresh))
        self.async_on_remove(async_track_time_interval(self.hass, self._refresh, timedelta(seconds=10)))

    @callback
    def _refresh(self, _event=None):
        self.async_write_ha_state()


class CompanionEnergy(CompanionPower):
    """Integrate measured watts without joining unrelated absolute counters."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR

    def __init__(self, client, source):
        super().__init__(client, source, "companion_energy")
        key = client.address.replace(":", "").lower()
        self._store = Store(client.hass, 1, f"ocular_evse.{key}_companion_energy")
        self._previous = None
        self._published = None
        self._total = None
        self._pending = False

    @property
    def available(self):
        return self._total is not None

    @property
    def native_value(self):
        return round(self._total, 6) if self._total is not None else None

    async def async_added_to_hass(self):
        saved = await self._store.async_load()
        if saved is not None:
            self._total = saved["kwh"]
        await super().async_added_to_hass()
        self._sample()

    @callback
    def _snapshot(self):
        self._pending = False
        return {"kwh": self._total}

    async def async_will_remove_from_hass(self):
        await super().async_will_remove_from_hass()
        if self._pending:
            await self._store.async_save(self._snapshot())

    @callback
    def _refresh(self, _event=None):
        self._sample()
        # BLE callbacks can arrive many times per second. Keep sampling every
        # change, but publish on the timer or a power/source transition.
        reading = self._previous[:2] if self._previous else None
        if reading != self._published or isinstance(_event, datetime):
            self._published = reading
            self.async_write_ha_state()

    def _sample(self):
        source, power = self._reading()
        now = time.monotonic()
        previous = self._previous
        self._previous = None
        if power is not None:
            self._previous = (source, power, now)
            if self._total is None:
                self._total = 0.0
            # Left rectangles suit stepped loads. Never fill a gap or a mode change.
            if previous and previous[0] == source and 0 < now - previous[2] <= 20:
                delta = previous[1] * (now - previous[2]) / 3_600_000
                self._total += delta
                if delta and not self._pending:
                    self._pending = True
                    self._store.async_delay_save(self._snapshot, 60)


class CompanionDiagnostic(OcularEntity, SensorEntity):
    """Refresh even when neither connection sends any packets."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_track_time_interval(
            self.hass, self._refresh, timedelta(seconds=10)
        ))

    @callback
    def _refresh(self, _now: datetime) -> None:
        self.async_write_ha_state()


class LiveCompanionDiagnostic(CompanionDiagnostic):
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.client.add_listener(self.async_write_ha_state))


class ChargingSource(LiveCompanionDiagnostic):
    _attr_translation_key = "charging_source"
    _attr_entity_category = None

    def __init__(self, client):
        super().__init__(client, "charging_source")

    @property
    def available(self):
        return self.native_value is not None

    @property
    def native_value(self):
        return activity(self.client, dt_util.now()).source


class StartPolicy(LiveCompanionDiagnostic):
    _attr_translation_key = "start_policy"

    def __init__(self, client):
        super().__init__(client, "start_policy", DEVICE_DIAGNOSTICS)

    @property
    def native_value(self):
        state = self.client.state
        stamp = state.policy_received_at
        if stamp and 0 <= (datetime.now(timezone.utc) - stamp).total_seconds() < 90:
            return state.start_policy
        return None

    @property
    def extra_state_attributes(self):
        return {"last_reply": self.client.state.policy_received_at}


class OfflineOutput(LiveCompanionDiagnostic):
    _attr_translation_key = "offline_output"

    def __init__(self, client):
        super().__init__(client, "offline_output", DEVICE_DIAGNOSTICS)

    @property
    def available(self):
        return self.client.offline_confirmed()

    @property
    def native_value(self):
        sample = self.client.offline_sample()
        return sample["output_state"] if sample else None

    @property
    def extra_state_attributes(self):
        sample = self.client.offline_sample()
        if not sample:
            return {}
        return {
            "measured_at": sample["received_at"],
            "power_w": sample["power"],
            "l1_current_a": sample["l1_current"],
            "plug_state": sample["plug_state"],
            "protocol_state": sample["protocol_state"],
        }


class ChargerMode(LiveCompanionDiagnostic):
    _attr_translation_key = "charger_mode"

    def __init__(self, client):
        super().__init__(client, "charger_mode", DEVICE_DIAGNOSTICS)

    @property
    def native_value(self):
        received = self.client.state.mode_received_at
        if received and 0 <= (datetime.now(timezone.utc) - received).total_seconds() < 90:
            return self.client.state.charger_mode
        return None

    @property
    def extra_state_attributes(self):
        state = self.client.state
        attrs = {"last_reply": state.mode_received_at}
        if self.native_value == "offline" and state.offline_schedule:
            attrs["schedule_read_at"] = state.schedule_last_received
            attrs["weekly_schedule"] = dict(state.offline_schedule)
        return attrs


class OcppReports(CompanionDiagnostic):
    """Track HA sensor reports independently of BLE, including repeated values."""

    _attr_translation_key = "ocpp_reports"

    def __init__(self, client, source, timeout_seconds=DEFAULT_PONG_TIMEOUT):
        super().__init__(client, "ocpp_reports", DEVICE_DIAGNOSTICS)
        self._source = source
        self._timeout_ms = timeout_seconds * 1000
        self._started = datetime.now(timezone.utc)

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        if not self._source:
            return "unconfigured"
        return pong_status(self.hass, self._source, self._timeout_ms, self._started)


def next_start(week, now):
    """Return the next enabled wall-clock start, including next week."""
    for offset in range(8):
        day = now + timedelta(days=offset)
        if not week:
            return None
        enabled, minute, _ = week[day.weekday()]
        candidate = day.replace(hour=minute // 60, minute=minute % 60, second=0, microsecond=0)
        if (enabled and candidate.timestamp() > now.timestamp()
                and datetime.fromtimestamp(candidate.timestamp(), now.tzinfo) == candidate):
            return candidate
    return None


def charging_status(client):
    plan = client.weekly
    if client.offline_confirmed():
        sample = client.offline_sample()
        if not sample:
            return "Waiting for Bluetooth telemetry"
        return "Charging offline" if sample["power"] > 1 else "Offline idle"
    if not plan.online():
        return "Waiting for charger mode"
    if not plan.linked():
        return "Configure OCPP entities"
    if not plan.recent():
        return "OCPP connection lost"
    connector = plan.value("ocpp_connector")
    run = plan.data.get("run")
    if connector == "Available":
        return "Waiting for vehicle"
    if connector == "SuspendedEV":
        return "Suspended by vehicle"
    if connector == "Charging":
        if not run or run.get("id") != plan.value("ocpp_transaction"):
            return "Charging via OCPP"
        if not run.get("solar") or plan.solar.reason == "Overnight":
            return "Charging on overnight schedule"
        if plan.solar.reason in ("Solar", "Solar start"):
            return "Charging from solar"
        return "Charging via OCPP"
    if connector not in ("Preparing", "SuspendedEVSE"):
        return {"Faulted": "Charger fault", "Finishing": "Finishing charge"}.get(
            connector, "Check connector status")
    if not plan.solar.enabled:
        if connector == "SuspendedEVSE":
            return "Suspended by charger"
        return "Waiting for overnight schedule" if any(
            row[0] for row in plan.week or ()) else "Ready to charge"
    reason = plan.solar.reason
    if reason == "Insufficient surplus":
        return ("Suspended - insufficient solar" if connector == "SuspendedEVSE"
                else "Waiting for sufficient solar")
    return {"Qualifying surplus": "Solar available - qualifying surplus",
            "Outside windows": "Waiting for scheduled window",
            "Overnight": "Waiting for overnight charging",
            "Solar": "Waiting for solar charging"}.get(reason, reason)


def configuration_health(client):
    plan = client.weekly
    if client.offline_confirmed():
        return "Offline mode - OCPP scheduling inactive"
    if not plan.online():
        return "Check Bluetooth connection and charger mode"
    if not plan.linked():
        return "Select OCPP entities in Configure"
    if not plan.recent():
        return "Check OCPP connection and pong sensor"
    for key, label in (("ocpp_connector", "connector"), ("ocpp_transaction", "transaction"),
                       ("ocpp_control", "charge control")):
        if plan.value(key) in ("unknown", "unavailable"):
            return f"Check OCPP {label} entity"
    if plan.solar.enabled and not plan.solar.linked():
        return "Complete solar setup in Configure"
    now = datetime.now(timezone.utc)
    readings = {}
    for key, name in (("solar_grid", "Grid"), ("solar_ev_power", "EV"), ("solar_generation", "Solar")):
        if not plan.options.get(key):
            continue
        state = client.hass.states.get(plan.options[key])
        if state is None or state.state in ("unknown", "unavailable"):
            return f"{name} meter unavailable - check Energy meters"
        if key == "solar_ev_power" and plan.value("ocpp_connector") != "Charging":
            continue
        value = watts(state, now, 45 if key == "solar_grid" else 90)
        if value is None:
            return f"{name} meter stale or invalid - check W or kW"
        if key != "solar_grid" and value < 0:
            return f"Check {name} meter sign"
        readings[key] = value
    if ("solar_grid" in readings and "solar_generation" in readings
            and -readings["solar_grid"] > readings["solar_generation"] + 500):
        return "Export exceeds solar - check grid sign or other generation"
    return "Ready"


class CompanionSummary(CompanionDiagnostic):
    def __init__(self, client, key):
        super().__init__(client, key)
        self._attr_translation_key = key
        if key != "configuration_health":
            self._attr_entity_category = None
        if key == "next_scheduled_charge":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        if self._attr_translation_key == "charging_status":
            return charging_status(self.client)
        if self._attr_translation_key == "configuration_health":
            return configuration_health(self.client)
        return next_start(self.client.weekly.week, dt_util.now())


class WeekStatus(LiveCompanionDiagnostic):
    _attr_translation_key = "weekly_schedule"

    def __init__(self, client):
        super().__init__(client, "weekly_schedule", DEVICE_REPEATED)

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        return self.client.weekly.status()

    @property
    def extra_state_attributes(self):
        plan = self.client.weekly
        return {"saved_week": plan.week, "last_event": plan.last_event,
                "solar_always": plan.solar.always, "schedule_autosave": bool(plan.options.get("schedule_autosave")),
                "solar_week": plan.solar.week, "solar_enabled": plan.solar.enabled,
                "surplus_w": plan.solar.surplus, "target_a": plan.solar.target,
                "solar_status": plan.solar.reason,
                "stop_due": (plan.data.get("run") or {}).get("stop")}


class OcularSensor(OcularEntity, SensorEntity):
    entity_description: OcularSensorDescription

    def __init__(self, client, description) -> None:
        super().__init__(client, description.key, description.device_group)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        attr = self.entity_description.state_attr
        if attr in _AC_MEASUREMENTS and self.client.state.last_ac_status_received is None:
            return None
        if attr in _SESSION_MEASUREMENTS and self.client.state.last_charge_status_received is None:
            return None
        if self.entity_description.state_attr == "connection_uptime":
            connected_since = self.client.state.connected_since
            if not self.client.state.connected or connected_since is None:
                return 0
            return round((datetime.now(timezone.utc) - connected_since).total_seconds())
        return getattr(self.client.state, self.entity_description.state_attr)

    @property
    def available(self) -> bool:
        return self.entity_description.always_available or super().available

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        state = self.client.state
        attr = self.entity_description.state_attr
        if attr in _AC_MEASUREMENTS or attr in _SESSION_MEASUREMENTS:
            received = (state.last_ac_status_received if attr in _AC_MEASUREMENTS
                        else state.last_charge_status_received)
            attributes = {"measurement_received_at": received.isoformat() if received else None}
            if attr in _SESSION_MEASUREMENTS:
                attributes.update({"session_active": state.raw_protocol_state == 14,
                                   "charge_id": state.charge_id or None,
                                   "context": "Current or latest reported charging session"})
            return attributes
        if attr == "rssi":
            return {"sampling": "Snapshot at Bluetooth connection; not continuously sampled",
                    "sampled_at": state.rssi_sampled_at.isoformat() if state.rssi_sampled_at else None}
        if self.entity_description.source_attr is not None:
            return {
                "source_packet": getattr(
                    self.client.state, self.entity_description.source_attr
                )
            }
        if self.entity_description.state_attr == "last_packet_type":
            command = self.client.state.last_packet_command
            return {
                "command": None if command is None else f"0x{command:04X}",
                "payload_length": self.client.state.last_packet_payload_length,
                "direction": "Received",
                "total_packets": self.client.state.total_packet_count,
                "operational_packets": self.client.state.operational_packet_count,
                "login_beacons": self.client.state.login_beacon_count,
                "consecutive_login_beacons": self.client.state.consecutive_login_beacon_count,
                "reauthentication_count": self.client.state.reauthentication_count,
                "command_counts": dict(self.client.state.packet_command_counts),
            }
        if self.entity_description.state_attr == "last_unknown_packet":
            command = self.client.state.last_unknown_packet_command
            received = self.client.state.last_unknown_packet_received
            return {
                "command": None if command is None else f"0x{command:04X}",
                "payload_length": self.client.state.last_unknown_packet_payload_length,
                "direction": "Received",
                "received_at": None if received is None else received.isoformat(),
            }
        if self.entity_description.state_attr == "last_connection_error":
            occurred = self.client.state.last_connection_error_time
            return {
                "occurred_at": None if occurred is None else occurred.isoformat(),
            }
        if self.entity_description.state_attr == "last_clock_sync":
            return {"source": state.last_clock_sync_source, "status": state.clock_sync_status}
        if self.entity_description.state_attr == "charger_clock_difference":
            checked = self.client.state.last_clock_check
            return {
                "meaning": "charger wall clock minus Home Assistant wall clock",
                "basis": state.clock_difference_basis,
                "checked_at": None if checked is None else checked.isoformat(),
                "status": self.client.state.clock_sync_status,
                "reason": self.client.state.clock_sync_reason,
            }
        if self.entity_description.state_attr == "last_charging_record":
            return dict(self.client.state.last_charging_record_data)
        if self.entity_description.state_attr == "schedule_draft_dirty":
            state = self.client.state
            return {
                "enabled_days": list(state.schedule_draft_enabled_days),
                "start_minutes": list(state.schedule_draft_start_minutes),
                "duration_minutes": list(state.schedule_draft_duration_minutes),
            }
        return None


ADVERTISEMENT_STALE_SECONDS = 120
ADVERTISEMENT_REFRESH_SECONDS = 15


@dataclass(frozen=True)
class _SignalSample:
    rssi: int
    source: str
    proxy_name: str
    observed_at: datetime
    monotonic_time: float


class OcularAdvertisementSignalSensor(OcularSensor):
    """Track HA's selected advertisement observation, not connected-link RSSI."""

    def __init__(self, client, description) -> None:
        super().__init__(client, description)
        self._sample: _SignalSample | None = None

    def _age(self) -> float | None:
        if self._sample is None:
            return None
        return max(0.0, time.monotonic() - self._sample.monotonic_time)

    @property
    def native_value(self) -> int | None:
        age = self._age()
        if age is None or age >= ADVERTISEMENT_STALE_SECONDS:
            return None
        return self._sample.rssi

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sample = self._sample
        age = self._age()
        return {
            "measurement_basis": "HA-selected Bluetooth advertisement; not active connection RSSI",
            "source": sample.source if sample else None,
            "proxy_name": sample.proxy_name if sample else None,
            "last_seen": sample.observed_at.isoformat() if sample else None,
            "age_seconds": round(age, 1) if age is not None else None,
            "stale": age is None or age >= ADVERTISEMENT_STALE_SECONDS,
            "stale_after_seconds": ADVERTISEMENT_STALE_SECONDS,
            "last_observed_rssi": sample.rssi if sample else None,
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(bluetooth.async_register_callback(
            self.hass, self._advertisement_received,
            {"address": self.client.address, "connectable": False},
            bluetooth.BluetoothScanningMode.PASSIVE,
        ))
        self.async_on_remove(async_track_time_interval(
            self.hass, self._refresh_signal,
            timedelta(seconds=ADVERTISEMENT_REFRESH_SECONDS),
        ))
        self._refresh_signal()

    @callback
    def _advertisement_received(self, service_info, _change) -> None:
        if self._accept_observation(service_info):
            self.async_write_ha_state()

    @callback
    def _refresh_signal(self, _now: datetime | None = None) -> None:
        # A cache read never advances last_seen unless HA has a newer observation.
        info = bluetooth.async_last_service_info(
            self.hass, self.client.address, connectable=False,
        )
        changed = self._accept_observation(info)
        if changed or self._sample is not None:
            self.async_write_ha_state()

    def _accept_observation(self, info) -> bool:
        if info is None or info.address.upper() != self.client.address.upper():
            return False
        now = time.monotonic()
        observed = info.time
        if (type(info.rssi) is not int or not -127 <= info.rssi <= 20
                or not isinstance(observed, (int, float)) or isinstance(observed, bool)
                or not math.isfinite(observed) or observed < 0 or observed > now + 1
                or not isinstance(info.source, str) or not info.source):
            return False
        if self._sample is not None and observed <= self._sample.monotonic_time:
            return False
        scanner = bluetooth.async_scanner_by_source(self.hass, info.source)
        proxy_name = scanner.name if scanner is not None else info.source
        self._sample = _SignalSample(
            info.rssi, info.source, proxy_name,
            datetime.now(timezone.utc) - timedelta(seconds=max(0.0, now - observed)),
            observed,
        )
        return True
