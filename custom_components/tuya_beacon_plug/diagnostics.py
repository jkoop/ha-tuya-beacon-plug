"""Diagnostics for Tuya Beacon Plug, with keys redacted."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_BEACON_KEY, CONF_LOCAL_KEY


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics without localKey or beaconKey values."""
    redacted = dict(entry.data)
    if CONF_LOCAL_KEY in redacted:
        redacted[CONF_LOCAL_KEY] = "**REDACTED**"
    if CONF_BEACON_KEY in redacted:
        redacted[CONF_BEACON_KEY] = "**REDACTED**"
    return {
        "entry": {
            "title": entry.title,
            "data": redacted,
            "unique_id": entry.unique_id,
        }
    }
