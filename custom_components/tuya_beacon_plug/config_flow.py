"""Config flow for local Tuya Beacon plugs."""

from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from .bluetooth_ready import async_bluetooth_problem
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
from .protocol import find_frame, key_bytes, match_switch_command

_LOGGER = logging.getLogger(__name__)

MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


class TuyaBeaconPlugConfigFlow(ConfigFlow, domain=DOMAIN):
    """Collect the plug MAC, localKey, then train beaconKey and node ID."""

    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._pending: dict[str, Any] = {}
        self._matches: list[dict[str, Any]] = []
        self._unsubscribers: list[Any] = []
        self._saw_raw = False
        self._listening = False

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the name, Bluetooth MAC, and Tuya localKey."""
        problem = await async_bluetooth_problem(self.hass)
        if problem:
            return self.async_abort(reason=problem)
        errors: dict[str, str] = {}
        if user_input is not None:
            name = str(user_input["name"]).strip()
            address = str(user_input[CONF_ADDRESS]).strip().upper()
            local_key = str(user_input[CONF_LOCAL_KEY]).strip()
            beacon_key = str(user_input.get(CONF_BEACON_KEY, "")).strip()
            node_raw = str(user_input.get(CONF_NODE_ID, "")).strip()
            source_raw = str(user_input.get(CONF_SOURCE_ID, "")).strip()
            if not name:
                errors["name"] = "invalid_name"
            if not MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_mac"
            try:
                key_bytes(local_key)
            except ValueError:
                errors[CONF_LOCAL_KEY] = "invalid_local_key"
            node_id: int | None = None
            if node_raw:
                try:
                    node_id = int(node_raw, 0)
                except ValueError:
                    errors[CONF_NODE_ID] = "invalid_node_id"
                else:
                    if not 1 <= node_id <= 0xFFFE:
                        errors[CONF_NODE_ID] = "invalid_node_id"
            source_id = DEFAULT_SOURCE_ID
            if source_raw:
                try:
                    source_id = int(source_raw, 0)
                except ValueError:
                    errors[CONF_SOURCE_ID] = "invalid_source_id"
                else:
                    if not 1 <= source_id <= 0xFFFE:
                        errors[CONF_SOURCE_ID] = "invalid_source_id"
            if beacon_key:
                try:
                    key_bytes(beacon_key)
                except ValueError:
                    errors[CONF_BEACON_KEY] = "invalid_beacon_key"
            if not errors:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                self._pending = {
                    "name": name,
                    CONF_ADDRESS: address,
                    CONF_LOCAL_KEY: local_key,
                }
                if beacon_key and node_id is not None:
                    self._pending[CONF_BEACON_KEY] = (
                        beacon_key.lower() if len(beacon_key) == 32 else beacon_key
                    )
                    self._pending[CONF_NODE_ID] = node_id
                    self._pending[CONF_SOURCE_ID] = source_id
                    return self.async_create_entry(title=name, data=self._pending)
                return await self.async_step_train()

        schema = vol.Schema(
            {
                vol.Required("name"): cv.string,
                vol.Required(CONF_ADDRESS): cv.string,
                vol.Required(CONF_LOCAL_KEY): cv.string,
                vol.Optional(CONF_BEACON_KEY, default=""): cv.string,
                vol.Optional(CONF_NODE_ID, default=""): cv.string,
                vol.Optional(CONF_SOURCE_ID, default=""): cv.string,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_train(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Listen for phone ON/OFF advertisements and recover beaconKey."""
        problem = await async_bluetooth_problem(self.hass)
        if problem:
            self._async_stop_training_listener()
            return self.async_abort(reason=problem)
        errors: dict[str, str] = {}
        self._async_start_training_listener()
        if user_input is not None:
            if user_input.get("manual"):
                self._async_stop_training_listener()
                return await self.async_step_manual()
            recovered = self._recover_from_matches()
            if recovered is None:
                if not self._saw_raw:
                    errors["base"] = "no_raw"
                elif not self._matches:
                    errors["base"] = "no_command"
                else:
                    errors["base"] = "mismatch"
            else:
                self._async_stop_training_listener()
                self._pending[CONF_BEACON_KEY] = recovered["beacon_key"]
                self._pending[CONF_NODE_ID] = recovered["node_id"]
                self._pending[CONF_SOURCE_ID] = recovered["source_id"]
                hub = self.hass.data.get(DOMAIN, {}).get("hub")
                if hub is None:
                    hub = BeaconPlugHub(self.hass)
                    await hub.async_load()
                    self.hass.data.setdefault(DOMAIN, {})["hub"] = hub
                await hub.async_observe_sequence(
                    recovered["beacon_key"], recovered["seq"]
                )
                return self.async_create_entry(
                    title=self._pending["name"], data=self._pending
                )

        return self.async_show_form(
            step_id="train",
            data_schema=vol.Schema({vol.Optional("manual", default=False): cv.boolean}),
            errors=errors,
            description_placeholders={"name": self._pending.get("name", "plug")},
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Accept a beaconKey and node ID copied from a previous capture."""
        problem = await async_bluetooth_problem(self.hass)
        if problem:
            return self.async_abort(reason=problem)
        errors: dict[str, str] = {}
        if user_input is not None:
            beacon_key = str(user_input[CONF_BEACON_KEY]).strip()
            node_raw = str(user_input[CONF_NODE_ID]).strip()
            source_raw = str(user_input.get(CONF_SOURCE_ID, "")).strip()
            try:
                key_bytes(beacon_key)
            except ValueError:
                errors[CONF_BEACON_KEY] = "invalid_beacon_key"
            try:
                node_id = int(node_raw, 0)
            except ValueError:
                errors[CONF_NODE_ID] = "invalid_node_id"
                node_id = 0
            if not errors and not 1 <= node_id <= 0xFFFE:
                errors[CONF_NODE_ID] = "invalid_node_id"
            source_id = DEFAULT_SOURCE_ID
            if source_raw:
                try:
                    source_id = int(source_raw, 0)
                except ValueError:
                    errors[CONF_SOURCE_ID] = "invalid_source_id"
                else:
                    if not 1 <= source_id <= 0xFFFE:
                        errors[CONF_SOURCE_ID] = "invalid_source_id"
            if not errors:
                self._pending[CONF_BEACON_KEY] = (
                    beacon_key.lower() if len(beacon_key) == 32 else beacon_key
                )
                self._pending[CONF_NODE_ID] = node_id
                self._pending[CONF_SOURCE_ID] = source_id
                return self.async_create_entry(
                    title=self._pending["name"], data=self._pending
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_BEACON_KEY): cv.string,
                vol.Required(CONF_NODE_ID): cv.string,
                vol.Optional(CONF_SOURCE_ID, default=hex(DEFAULT_SOURCE_ID)): cv.string,
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    def _async_start_training_listener(self) -> None:
        """Subscribe to every advertisement so phone command frames can be heard."""
        if self._listening:
            return
        self._listening = True

        @callback
        def _async_seen(
            service_info: bluetooth.BluetoothServiceInfoBleak,
            _change: bluetooth.BluetoothChange,
        ) -> None:
            raw = getattr(service_info, "raw", None)
            if not raw:
                return
            self._saw_raw = True
            frame = find_frame(raw)
            if frame is None:
                return
            matched = match_switch_command(frame, self._pending[CONF_LOCAL_KEY])
            if matched is None:
                return
            self._matches.append(matched)
            _LOGGER.debug(
                "Captured Beacon training frame node=%s seq=%s on=%s source=%s",
                matched["node_id"],
                matched["seq"],
                matched["is_on"],
                matched["source_id"],
            )

        for connectable in (True, False):
            unsubscribe = bluetooth.async_register_callback(
                self.hass,
                _async_seen,
                {"connectable": connectable},
                bluetooth.BluetoothScanningMode.ACTIVE,
            )
            self._unsubscribers.append(unsubscribe)

    def _async_stop_training_listener(self) -> None:
        """Drop advertisement subscriptions when training ends."""
        while self._unsubscribers:
            unsubscribe = self._unsubscribers.pop()
            unsubscribe()
        self._listening = False

    def _recover_from_matches(self) -> dict[str, Any] | None:
        """Require matching beaconKey and node ID across captured commands."""
        if not self._matches:
            return None
        beacon = self._matches[0]["beacon_key"]
        node_id = self._matches[0]["node_id"]
        source_id = self._matches[0]["source_id"]
        seq = self._matches[0]["seq"]
        for match in self._matches[1:]:
            if (
                match["beacon_key"] != beacon
                or match["node_id"] != node_id
                or match["source_id"] != source_id
            ):
                return None
            seq = max(seq, match["seq"])
        return {
            "beacon_key": beacon.hex(),
            "node_id": node_id,
            "source_id": source_id,
            "seq": seq,
        }

    @callback
    def async_remove(self) -> None:
        """Stop listening if the user closes the flow."""
        self._async_stop_training_listener()
        super().async_remove()
