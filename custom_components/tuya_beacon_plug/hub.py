"""Shared sequence counter and radio lock for Beacon plugs on one mesh."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import ADVERTISE_SECONDS, STORE_KEY, STORE_VERSION
from .protocol import build_switch_frame, find_frame, key_bytes, parse_frame
from .radio import async_advertise_frame

_LOGGER = logging.getLogger(__name__)


class BeaconPlugHub:
    """Serialize advertisements and keep the mesh sequence ahead of the phone."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._lock = asyncio.Lock()
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self._sequences: dict[str, int] = {}

    async def async_load(self) -> None:
        """Restore persisted sequence numbers after a restart."""
        stored = await self._store.async_load()
        if not stored:
            self._sequences = {}
            return
        sequences = stored.get("sequences", {})
        cleaned: dict[str, int] = {}
        for key, value in sequences.items():
            try:
                cleaned[str(key)] = int(value) & 0xFFFF
            except (TypeError, ValueError):
                continue
        self._sequences = cleaned

    async def async_observe_sequence(self, beacon_key: str, seq: int) -> None:
        """Move the counter forward when a phone or plug frame is newer."""
        current = self._sequences.get(beacon_key, 0)
        if seq > current:
            self._sequences[beacon_key] = seq & 0xFFFF
            await self._store.async_save({"sequences": self._sequences})

    async def async_next_sequence(self, beacon_key: str) -> int:
        """Return the next sequence number for this home beaconKey."""
        current = self._sequences.get(beacon_key, 0)
        nxt = (current + 1) & 0xFFFF
        if nxt == 0:
            nxt = 1
        self._sequences[beacon_key] = nxt
        await self._store.async_save({"sequences": self._sequences})
        return nxt

    async def async_send_switch(
        self,
        *,
        node_id: int,
        is_on: bool,
        local_key: str,
        beacon_key: str,
        source_id: int,
    ) -> None:
        """Build and advertise one unicast switch command."""
        async with self._lock:
            seq = await self.async_next_sequence(beacon_key)
            frame = build_switch_frame(
                node_id, seq, is_on, local_key, beacon_key, source_id
            )
            _LOGGER.debug(
                "Advertising Beacon switch command node=%s seq=%s on=%s source=%s",
                node_id,
                seq,
                is_on,
                source_id,
            )
            await async_advertise_frame(frame, ADVERTISE_SECONDS)

    def parse_plug_advertisement(
        self,
        raw: bytes | None,
        local_key: str,
        beacon_key: str,
        node_id: int,
        source_id: int,
    ) -> dict | None:
        """Parse a raw advertisement if it is a P2 frame related to this plug."""
        if not raw:
            return None
        frame = find_frame(raw)
        if frame is None:
            return None
        parsed = parse_frame(frame, key_bytes(local_key), key_bytes(beacon_key))
        if parsed is None:
            parsed = parse_frame(frame, key_bytes(beacon_key), key_bytes(beacon_key))
        if parsed is None:
            return None
        destination = int.from_bytes(parsed["dst"], "big")
        source = int.from_bytes(parsed["src"], "big")
        source_bytes = source_id.to_bytes(2, "big")
        if parsed["src"] == source_bytes and destination == node_id:
            return parsed
        report_destinations = (b"\x80\x00", b"\x80\x01", source_bytes)
        if parsed["dst"] in report_destinations and source == node_id:
            return parsed
        return None
