"""Config flow for Ocular EVSE."""

from __future__ import annotations

import re

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.helpers import entity_registry as er

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig
from homeassistant.const import CONF_ADDRESS
from .const import (
    CONF_COMPANION, CONF_PIN, CONF_PONG, CONF_PONG_TIMEOUT, CONF_USER_ID,
    DEFAULT_PONG_TIMEOUT, DEFAULT_USER_ID, DOMAIN,
)


def _profile_fields(options):
    source = vol.Optional(CONF_PONG)
    if options.get(CONF_PONG):
        source = vol.Optional(CONF_PONG, description={"suggested_value": options[CONF_PONG]})
    links = {}
    for key, domain in (("ocpp_control", "switch"), ("ocpp_transaction", "sensor"),
                        ("ocpp_connector", "sensor")):
        field = vol.Optional(key, description={"suggested_value": options[key]}) if options.get(key) else vol.Optional(key)
        links[field] = EntitySelector(EntitySelectorConfig(domain=domain, integration="ocpp"))
    for key, domain in (("solar_grid", "sensor"), ("solar_ev_power", "sensor"),
                        ("solar_generation", "sensor"), ("solar_limit", "number")):
        field = vol.Optional(key, description={"suggested_value": options[key]}) if options.get(key) else vol.Optional(key)
        selector = {"domain": domain}
        if key == "solar_limit":
            selector["integration"] = "ocpp"
        links[field] = EntitySelector(EntitySelectorConfig(**selector))
    for key, default, low, high in (("solar_reserve", 200, 0, 5000),
                                    ("solar_delay", 15, 15, 1800),
                                    ("solar_voltage", 240, 200, 260),
                                    ("solar_max", 32, 6, 32)):
        links[vol.Optional(key, default=options.get(key, default))] = vol.All(
            vol.Coerce(int), vol.Range(min=low, max=high)
        )
    return {
        vol.Optional("solar_charger", default=options.get("solar_charger", "")): str,
        **links,
        vol.Optional("schedule_autosave", default=options.get("schedule_autosave", False)): bool,
        vol.Required(CONF_COMPANION, default=options.get(CONF_COMPANION, False)): bool,
        source: EntitySelector(EntitySelectorConfig(domain="sensor", integration="ocpp")),
        vol.Optional(
            CONF_PONG_TIMEOUT, default=options.get(CONF_PONG_TIMEOUT, DEFAULT_PONG_TIMEOUT)
        ): vol.All(vol.Coerce(int), vol.Range(min=1)),
    }


def _meter_errors(flow, values):
    """Allow unclassified meters, but reject incompatible or circular inputs."""
    errors = {}
    seen = set()
    for key in ("solar_grid", "solar_ev_power", "solar_generation"):
        entity_id = values.get(key)
        if not entity_id:
            continue
        hass = getattr(flow, "hass", None)
        state = hass.states.get(entity_id) if hass else None
        if entity_id in seen:
            errors[key] = "duplicate_meter"
        elif state and (state.attributes.get("ocular_meter_output")
                        or (state.state not in ("unknown", "unavailable")
                            and state.attributes.get("unit_of_measurement") not in ("W", "kW"))):
            errors[key] = "invalid_meter"
        seen.add(entity_id)
    return errors


GROUPS = {
    "profile": (CONF_COMPANION,),
    "charger": (CONF_PONG, "ocpp_control", "ocpp_transaction", "ocpp_connector"),
    "meters": ("solar_grid", "solar_ev_power", "solar_generation"),
    "solar": ("solar_charger", "solar_limit", "solar_reserve", "solar_delay", "solar_max"),
    "scheduling": ("schedule_autosave",),
    "advanced": ("solar_voltage", CONF_PONG_TIMEOUT),
}
SUFFIXES = {
    CONF_PONG: "latency_pong", "ocpp_control": "charge_control",
    "ocpp_transaction": "transaction_id", "ocpp_connector": "status_connector",
    "solar_limit": "session_current_limit", "solar_ev_power": "power_active_import",
}


def _suggest(registry, anchor=None):
    """Only suggest unambiguous, enabled entities from one OCPP device."""
    entries = [e for e in registry.entities.values()
               if e.platform == "ocpp" and e.device_id and not e.disabled_by]
    devices = {e.device_id for e in entries if not anchor or e.entity_id == anchor}
    if len(devices) != 1:
        return {}
    result = {}
    for key, suffix in SUFFIXES.items():
        matches = [e.entity_id for e in entries if e.device_id in devices
                   and e.entity_id.endswith("_" + suffix)]
        if len(matches) == 1:
            result[key] = matches[0]
    return result


def _link_errors(registry, values):
    devices = set()
    for key in SUFFIXES:
        if values.get(key):
            entry = registry.async_get(values[key])
            if entry and entry.platform == "ocpp" and entry.device_id:
                devices.add(entry.device_id)
    if len(devices) > 1:
        return {"base": "mixed_devices"}
    if values.get("solar_limit") and not values["solar_limit"].endswith("_session_current_limit"):
        return {"base": "wrong_limit"}
    return {}


def _fields(keys, options):
    return vol.Schema({k: v for k, v in _profile_fields(options).items() if k.schema in keys})


def _replace(options, keys, submitted):
    return {**{k: v for k, v in options.items() if k not in keys},
            **{k: v for k, v in submitted.items() if k in keys}}


def _schema(default_address=""):
    return vol.Schema({
        vol.Required(CONF_ADDRESS, default=default_address): str,
        vol.Required(CONF_PIN): vol.All(str, vol.Length(min=6, max=6)),
        vol.Optional(CONF_USER_ID, default=DEFAULT_USER_ID): vol.All(str, vol.Length(min=1, max=16)),
    })


class OcularOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        return self.async_show_menu(step_id="init", menu_options=list(GROUPS))

    def _group(self, step, user_input):
        keys = GROUPS[step]
        old = self.config_entry.options
        registry = er.async_get(self.hass)
        errors = {}
        values = dict(old)
        if user_input is None:
            if step in ("charger", "meters", "solar"):
                values = {**_suggest(registry, old.get(CONF_PONG)), **old}
        else:
            values = _replace(old, keys, user_input)
            if step == "meters":
                errors = _meter_errors(self, values)
            if not errors and step in ("charger", "meters", "solar"):
                errors = _link_errors(registry, values)
            client = getattr(self.config_entry, "runtime_data", None)
            if client and client.weekly.data.get("run") and any(
                    old.get(k) != values.get(k) for k in (*SUFFIXES, "solar_grid", "solar_charger", CONF_COMPANION)):
                errors = {"base": "active_session"}
            if not errors:
                return self.async_create_entry(title="", data=values)
        return self.async_show_form(step_id=step, data_schema=_fields(keys, values), errors=errors)

    async def async_step_profile(self, user_input=None):
        return self._group("profile", user_input)

    async def async_step_charger(self, user_input=None):
        return self._group("charger", user_input)

    async def async_step_meters(self, user_input=None):
        return self._group("meters", user_input)

    async def async_step_solar(self, user_input=None):
        return self._group("solar", user_input)

    async def async_step_scheduling(self, user_input=None):
        return self._group("scheduling", user_input)

    async def async_step_advanced(self, user_input=None):
        return self._group("advanced", user_input)


class OcularEvseConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OcularOptionsFlow:
        return OcularOptionsFlow()

    def __init__(self):
        self._address = ""
        self._options = {}
        self._connection = {}
        self._suggested = {}

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak):
        self._address = discovery_info.address
        await self.async_set_unique_id(self._address)
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {"name": discovery_info.name or self._address}
        return await self.async_step_user()

    async def async_step_user(self, user_input=None):
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=_fields(GROUPS["profile"], {}))
        self._options = {CONF_COMPANION: user_input[CONF_COMPANION]}
        return await self.async_step_connection()

    async def async_step_connection(self, user_input=None):
        errors = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            if not re.fullmatch(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}", address):
                errors["address"] = "invalid_address"
            try:
                user_input[CONF_PIN].encode("ascii")
                user_input.get(CONF_USER_ID, DEFAULT_USER_ID).encode("ascii")
            except UnicodeEncodeError:
                errors["base"] = "ascii_only"
            if not errors:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                self._connection = {**user_input, CONF_ADDRESS: address}
                if self._options[CONF_COMPANION]:
                    return await self.async_step_ocpp()
                return await self.async_step_review()
        return self.async_show_form(step_id="connection", data_schema=_schema(self._address), errors=errors)

    async def async_step_ocpp(self, user_input=None):
        registry = er.async_get(self.hass)
        if user_input is not None:
            self._options.update(user_input)
            self._suggested = _suggest(registry, user_input.get(CONF_PONG))
            return await self.async_step_links()
        return self.async_show_form(step_id="ocpp", data_schema=_fields((CONF_PONG,), _suggest(registry)))

    async def async_step_links(self, user_input=None):
        keys = GROUPS["charger"][1:] + GROUPS["scheduling"]
        errors = {}
        if user_input is not None:
            values = _replace(self._options, keys, user_input)
            errors = _link_errors(er.async_get(self.hass), values)
            if not errors:
                self._options = values
                if user_input.get("setup_solar"):
                    return await self.async_step_solar()
                return await self.async_step_review()
        schema = _fields(keys, user_input or self._suggested).extend({
            vol.Optional("setup_solar", default=False): bool})
        return self.async_show_form(step_id="links", data_schema=schema, errors=errors)

    async def async_step_solar(self, user_input=None):
        keys = GROUPS["meters"] + GROUPS["solar"]
        errors = {}
        if user_input is not None:
            values = _replace(self._options, keys, user_input)
            errors = _meter_errors(self, values) or _link_errors(er.async_get(self.hass), values)
            if not errors:
                self._options = values
                return await self.async_step_review()
        return self.async_show_form(step_id="solar", data_schema=_fields(keys, user_input or self._suggested),
                                    errors=errors)

    async def async_step_review(self, user_input=None):
        if user_input is not None:
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="BESEN / Ocular EVSE", data=self._connection,
                                           options=self._options)
        seen = bluetooth.async_ble_device_from_address(self.hass, self._connection[CONF_ADDRESS],
                                                       connectable=True)
        message = "Bluetooth device detected." if seen else "No connectable advertisement yet. Check proxy range and close phone apps."
        if self._options[CONF_COMPANION]:
            missing = [k for k in GROUPS["charger"] if not self._options.get(k)]
            if missing:
                message += " OCPP mappings incomplete. Finish in Configure."
            else:
                pong = self.hass.states.get(self._options[CONF_PONG])
                message += (" OCPP pong sensor available." if pong and pong.state not in ("unknown", "unavailable")
                            else " No OCPP pong reading. Check the OCPP server.")
            if self._options.get("solar_grid"):
                grid = self.hass.states.get(self._options["solar_grid"])
                if grid and grid.state not in ("unknown", "unavailable"):
                    message += f" Grid reading {grid.state} {grid.attributes.get('unit_of_measurement', '')}. Check that export is negative."
        return self.async_show_form(step_id="review", data_schema=vol.Schema({}), last_step=True,
                                    description_placeholders={"summary": message})
