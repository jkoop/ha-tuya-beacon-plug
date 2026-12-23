"""Local Tuya Beacon plug control over Bluetooth advertisements."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .bluetooth_ready import (
    async_bluetooth_problem,
    async_set_bluetooth_issue,
    bluetooth_problem_message,
)
from .const import DOMAIN, PLATFORMS
from .hub import BeaconPlugHub


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one plug from a config entry."""
    problem = await async_bluetooth_problem(hass)
    async_set_bluetooth_issue(hass, problem)
    if problem:
        raise ConfigEntryNotReady(bluetooth_problem_message(problem))
    domain_data = hass.data.setdefault(DOMAIN, {})
    hub = domain_data.get("hub")
    if hub is None:
        hub = BeaconPlugHub(hass)
        await hub.async_load()
        domain_data["hub"] = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a plug config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and not hass.config_entries.async_loaded_entries(DOMAIN):
        hass.data.pop(DOMAIN, None)
        async_set_bluetooth_issue(hass, None)
    return unloaded
