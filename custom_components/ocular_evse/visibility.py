"""Profile-specific display defaults for existing entity registry entries."""

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STANDALONE = {
    "charging", "repeated_schedule", "start_current", "once_delay_minutes",
    "once_duration_minutes", "once_energy_kwh", "apply_schedule", "discard_schedule",
    "refresh_schedule", "start_once_off", "synchronize_time",
}
OFFLINE_BUTTONS = {"stop_offline", "sync_offline_clock"}


async def async_apply_visibility(hass, entry, client):
    """Change visibility only. Retain user hides and explicit unhide choices."""
    registry = er.async_get(hass)
    prefix = client.address + "_"
    controls = {}
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.platform != DOMAIN or not item.unique_id.startswith(prefix):
            continue
        key = item.unique_id[len(prefix):]
        if key in STANDALONE | OFFLINE_BUTTONS:
            controls[key] = item
    if not controls:
        return

    store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}_visibility")
    prior = await store.async_load() or {}
    hidden = set(prior.get("hidden", []))
    visible = set(prior.get("visible", []))
    for key, item in controls.items():
        if item.hidden_by == er.RegistryEntryHider.USER:
            hidden.discard(key)
            continue
        if key in hidden and item.hidden_by is None:
            visible.add(key)
            hidden.discard(key)
        if key in visible:
            continue
        if key in OFFLINE_BUTTONS or client.companion:
            if item.hidden_by is None:
                registry.async_update_entity(item.entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION)
            hidden.add(key)
        elif key in hidden:
            if item.hidden_by == er.RegistryEntryHider.INTEGRATION:
                registry.async_update_entity(item.entity_id, hidden_by=None)
            hidden.discard(key)
    updated = {"hidden": sorted(hidden), "visible": sorted(visible)}
    if prior != updated:
        await store.async_save(updated)
