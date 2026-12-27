"""Config flow for Ocular EVSE."""

from __future__ import annotations

import re
from typing import Any
import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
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


class OcularOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        errors = _meter_errors(self, user_input or {})
        if user_input is not None and not errors:
            return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(
            step_id="init", errors=errors,
            data_schema=vol.Schema(_profile_fields(user_input or self.config_entry.options))
        )


def _schema(default_address: str = "") -> vol.Schema:
    return vol.Schema({
        **_profile_fields({}),
        vol.Required(CONF_ADDRESS, default=default_address): str,
        vol.Required(CONF_PIN): vol.All(str, vol.Length(min=6, max=6)),
        vol.Optional(CONF_USER_ID, default=DEFAULT_USER_ID): vol.All(str, vol.Length(min=1, max=16)),
    })


class OcularEvseConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OcularOptionsFlow:
        return OcularOptionsFlow()

    def __init__(self) -> None:
        self._address = ""

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        self._address = discovery_info.address
        await self.async_set_unique_id(self._address)
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {"name": discovery_info.name or self._address}
        return await self.async_step_user()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = _meter_errors(self, user_input or {})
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
                data = dict(user_input)
                data[CONF_ADDRESS] = address
                profile_keys = ("schedule_autosave", CONF_COMPANION, CONF_PONG, CONF_PONG_TIMEOUT,
                                "ocpp_control", "ocpp_transaction", "ocpp_connector",
                                "solar_grid", "solar_ev_power", "solar_generation", "solar_limit", "solar_charger",
                                "solar_max", "solar_reserve", "solar_delay", "solar_voltage")
                options = {key: data.pop(key) for key in profile_keys if key in data}
                return self.async_create_entry(
                    title="BESEN / Ocular EVSE", data=data, options=options
                )
        return self.async_show_form(step_id="user", data_schema=_schema(self._address), errors=errors)
