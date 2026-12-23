"""Switch platform for local Tuya Beacon plugs."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .bluetooth_ready import async_bluetooth_problem, bluetooth_problem_message
from .const import (
    CONF_ADDRESS,
    CONF_BEACON_KEY,
    CONF_LOCAL_KEY,
    CONF_NODE_ID,
    CONF_SOURCE_ID,
    DEFAULT_SOURCE_ID,
    DOMAIN,
)
from .hub import BeaconPlugHub
from .protocol import OFF_PAYLOAD, ON_PAYLOAD
from .radio import RadioError

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the plug switch for this config entry."""
    hub: BeaconPlugHub = hass.data[DOMAIN]["hub"]
    async_add_entities([TuyaBeaconPlugSwitch(hub, entry)])


class TuyaBeaconPlugSwitch(SwitchEntity):
    """Optimistic switch that broadcasts a P2 DP-set advertisement."""

    _attr_assumed_state = True
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, hub: BeaconPlugHub, entry: ConfigEntry) -> None:
        self._hub = hub
        self._entry = entry
        self._attr_unique_id = entry.data[CONF_ADDRESS]
        self._attr_is_on = False
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, entry.data[CONF_ADDRESS])},
            identifiers={(DOMAIN, entry.data[CONF_ADDRESS])},
            name=entry.title,
            manufacturer="Tuya Beacon",
            model="Beacon plug",
        )

    async def async_added_to_hass(self) -> None:
        """Follow phone commands so the optimistic state stays in step."""

        @callback
        def _async_seen(
            service_info: bluetooth.BluetoothServiceInfoBleak,
            _change: bluetooth.BluetoothChange,
        ) -> None:
            raw = getattr(service_info, "raw", None)
            parsed = self._hub.parse_plug_advertisement(
                raw,
                self._entry.data[CONF_LOCAL_KEY],
                self._entry.data[CONF_BEACON_KEY],
                int(self._entry.data[CONF_NODE_ID]),
                int(self._entry.data.get(CONF_SOURCE_ID, DEFAULT_SOURCE_ID)),
            )
            if parsed is None:
                return
            self.hass.async_create_task(
                self._hub.async_observe_sequence(
                    self._entry.data[CONF_BEACON_KEY], parsed["seq"]
                )
            )
            payload = parsed["payload"]
            if payload.startswith(ON_PAYLOAD):
                self._attr_is_on = True
                self.async_write_ha_state()
            elif payload.startswith(OFF_PAYLOAD):
                self._attr_is_on = False
                self.async_write_ha_state()

        for connectable in (True, False):
            self.async_on_remove(
                bluetooth.async_register_callback(
                    self.hass,
                    _async_seen,
                    {"connectable": connectable},
                    bluetooth.BluetoothScanningMode.ACTIVE,
                )
            )

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Advertise a local ON command."""
        await self._async_set_power(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Advertise a local OFF command."""
        await self._async_set_power(False)

    async def _async_set_power(self, is_on: bool) -> None:
        """Send the command, then assume the plug obeyed it."""
        problem = await async_bluetooth_problem(self.hass)
        if problem:
            raise HomeAssistantError(bluetooth_problem_message(problem))
        try:
            await self._hub.async_send_switch(
                node_id=int(self._entry.data[CONF_NODE_ID]),
                is_on=is_on,
                local_key=self._entry.data[CONF_LOCAL_KEY],
                beacon_key=self._entry.data[CONF_BEACON_KEY],
                source_id=int(self._entry.data.get(CONF_SOURCE_ID, DEFAULT_SOURCE_ID)),
            )
        except RadioError as err:
            raise HomeAssistantError(str(err)) from err
        self._attr_is_on = is_on
        self.async_write_ha_state()
