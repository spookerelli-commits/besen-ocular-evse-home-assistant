"""Ocular EVSE integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .client import OcularEvseClient
from .visibility import async_apply_visibility
from .const import COMPANION_PLATFORMS, CONF_COMPANION, CONF_PIN, CONF_USER_ID, DEFAULT_USER_ID, DOMAIN, PLATFORMS


type OcularConfigEntry = ConfigEntry[OcularEvseClient]


async def async_setup_entry(hass: HomeAssistant, entry: OcularConfigEntry) -> bool:
    client = OcularEvseClient(
        hass, entry.data["address"], entry.data[CONF_PIN], entry.data.get(CONF_USER_ID, DEFAULT_USER_ID)
    )
    client.companion = entry.options.get(CONF_COMPANION, False)
    client.weekly.options = dict(entry.options)
    entry.runtime_data = client
    await client.load_charging_records()
    # Register/reuse the main device before concurrently loading child platforms.
    # Keep the same identifiers and metadata so existing registry IDs survive.
    main_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, client.address)},
        connections={("bluetooth", client.address)},
        manufacturer="BESEN / Ocular",
        model="BS20",
        name="BESEN / Ocular EVSE",
    )
    client.main_device_id = main_device.id
    await hass.config_entries.async_forward_entry_setups(
        entry, COMPANION_PLATFORMS if client.companion else PLATFORMS
    )
    await async_apply_visibility(hass, entry, client)
    await client.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OcularConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(
        entry, COMPANION_PLATFORMS if entry.runtime_data.companion else PLATFORMS
    ):
        return False
    await entry.runtime_data.stop()
    return True
