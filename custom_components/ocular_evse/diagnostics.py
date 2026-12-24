"""Cached, allowlisted configuration entry diagnostics."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import OcularConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: OcularConfigEntry
) -> dict[str, object]:
    """Export cached telemetry without including configuration or identifiers."""
    client = getattr(entry, "runtime_data", None)
    if client is None:
        return {"loaded": False}

    state = client.state
    last_packet = state.last_operational_packet_received
    result = {
        "loaded": True,
        "transport": "bluetooth",
        "ocpp_companion": client.companion,
        "connection": {
            "connected": state.connected,
            "authenticated": state.authenticated,
            "rssi_at_connection_dbm": state.rssi,
            "reconnects_today": state.reconnect_count,
            "reauthentication_count": state.reauthentication_count,
            "last_operational_packet": last_packet.isoformat() if last_packet else None,
            "packet_counts": dict(state.packet_command_counts),
        },
        "charging": {"source": "Use OCPP for live values"} if client.companion else {
            "reported_current_limit_a": state.configured_current,
            "current_limit_readback_received": state.last_current_readback is not None,
            "raw_protocol_state": state.raw_protocol_state,
            "raw_output_state": state.raw_output_state,
            "raw_plug_state": state.raw_plug_state,
            "error_bitfield": state.error_bitfield,
        },
        "schedule": {
            "available": state.schedule_available,
            "changes_pending": state.schedule_draft_dirty,
            "has_verified_write": state.schedule_last_verified is not None,
        },
        "clock": {"difference_seconds": state.charger_clock_difference},
    }
    if client.companion:
        stamp = state.mode_received_at
        result["companion"] = {
            "last_reported_mode": state.charger_mode,
            "mode_received_at": stamp.isoformat() if stamp else None,
            "offline_schedule_cached": state.offline_schedule is not None,
            "offline_sample_fresh": client.offline_sample() is not None,
        }
        result["schedule"] = {"writes_enabled": client.can_apply_offline_schedule()}
    return result
