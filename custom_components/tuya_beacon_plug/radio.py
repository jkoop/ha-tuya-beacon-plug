"""Transmit P2 frames from the local Bluetooth adapter.

Home Assistant owns scanning. This module only advertises. BlueZ D-Bus
ServiceUUIDs keep UUID order and duplicates, which P2 frames need. Raw HCI
advertising is a fallback when D-Bus is unavailable and the process has
CAP_NET_RAW.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import socket
import struct
import time
from typing import Any

from .protocol import advertisement, frame_service_uuids

_LOGGER = logging.getLogger(__name__)

BLUEZ = "org.bluez"
ADAPTER_IFACE = "org.bluez.Adapter1"
AD_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
AD_IFACE = "org.bluez.LEAdvertisement1"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
AD_PATH_PREFIX = "/org/bluez/tuya_beacon_plug/advertisement"


class RadioError(Exception):
    """Raised when the local adapter cannot transmit a command frame."""


async def async_advertise_frame(frame: bytes, hold_seconds: float) -> None:
    """Advertise one P2 frame, preferring BlueZ D-Bus over raw HCI."""
    try:
        await _async_advertise_dbus(frame, hold_seconds)
        return
    except Exception as dbus_err:  # noqa: BLE001 - fallback path must catch D-Bus failures
        _LOGGER.debug("BlueZ D-Bus advertising failed: %s", dbus_err)
        try:
            await asyncio.to_thread(_advertise_hci, frame, hold_seconds)
            return
        except Exception as hci_err:
            raise RadioError(
                "Could not advertise the Beacon command. Home Assistant needs "
                "the host BlueZ D-Bus socket, or CAP_NET_RAW for HCI fallback. "
                f"D-Bus error: {dbus_err}. HCI error: {hci_err}."
            ) from hci_err


async def _async_advertise_dbus(frame: bytes, hold_seconds: float) -> None:
    """Register a short-lived LE advertisement whose ServiceUUIDs are the frame."""
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus
    from dbus_fast.constants import PropertyAccess
    from dbus_fast.service import ServiceInterface, dbus_property, method

    uuids = frame_service_uuids(frame)

    class _Advertisement(ServiceInterface):
        def __init__(self) -> None:
            super().__init__(AD_IFACE)
            self._uuids = uuids

        @method()
        def Release(self) -> None:
            return None

        @dbus_property(access=PropertyAccess.READ)
        def Type(self) -> s:  # noqa: F821
            return "peripheral"

        @dbus_property(access=PropertyAccess.READ)
        def ServiceUUIDs(self) -> "as":
            return self._uuids

        @dbus_property(access=PropertyAccess.READ)
        def Timeout(self) -> q:  # noqa: F821
            timeout = int(hold_seconds) + 1
            timeout = max(timeout, 1)
            return timeout

    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        adapter_path = await _async_adapter_path(bus)
        path = f"{AD_PATH_PREFIX}{os.getpid()}_{secrets.token_hex(4)}"
        advert = _Advertisement()
        bus.export(path, advert)
        introspection = await bus.introspect(BLUEZ, adapter_path)
        proxy = bus.get_proxy_object(BLUEZ, adapter_path, introspection)
        manager = proxy.get_interface(AD_MANAGER_IFACE)
        await manager.call_register_advertisement(path, {})
        try:
            await asyncio.sleep(hold_seconds)
        finally:
            try:
                await manager.call_unregister_advertisement(path)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Unregister advertisement failed: %s", err)
            bus.unexport(path, advert)
    finally:
        bus.disconnect()


async def _async_adapter_path(bus: Any) -> str:
    """Return the first BlueZ adapter that can advertise."""
    introspection = await bus.introspect(BLUEZ, "/")
    proxy = bus.get_proxy_object(BLUEZ, "/", introspection)
    manager = proxy.get_interface(OBJECT_MANAGER)
    objects = await manager.call_get_managed_objects()
    for path, interfaces in objects.items():
        if AD_MANAGER_IFACE in interfaces and ADAPTER_IFACE in interfaces:
            return path
    raise RadioError("No BlueZ adapter with LE advertising was found")


def _advertise_hci(frame: bytes, hold_seconds: float) -> None:
    """Broadcast the raw 31-byte advertisement through an HCI user socket."""
    ads = advertisement(frame)
    adapter_index = 0
    env_adapter = os.environ.get("TUYA_BEACON_ADAPTER", "hci0")
    if env_adapter.startswith("hci") and env_adapter[3:].isdigit():
        adapter_index = int(env_adapter[3:])

    def command(
        channel: socket.socket,
        ocf: int,
        payload: bytes = b"",
        allow_disabled: bool = False,
    ) -> bytes:
        opcode = 0x2000 | ocf
        channel.setsockopt(
            0, 2, struct.pack("<IIIH2x", 0x10, (1 << 14) | (1 << 15), 0, opcode)
        )
        channel.send(
            b"\x01" + opcode.to_bytes(2, "little") + bytes([len(payload)]) + payload
        )
        deadline = time.monotonic() + 5
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Bluetooth HCI command timed out")
            channel.settimeout(max(0.01, remaining))
            packet = channel.recv(512)
            if (
                len(packet) >= 7
                and packet[:2] == b"\x04\x0e"
                and packet[4:6] == opcode.to_bytes(2, "little")
            ):
                status, reply = packet[6], packet[7:]
                break
            if (
                len(packet) >= 7
                and packet[:2] == b"\x04\x0f"
                and packet[5:7] == opcode.to_bytes(2, "little")
                and packet[3]
            ):
                status, reply = packet[3], b""
                break
        if status and not (allow_disabled and status == 0x0C):
            raise RuntimeError(f"Bluetooth command {ocf:#x}: status {status:#x}")
        return reply

    channel = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI)
    try:
        channel.bind((adapter_index,))
        command(channel, 0x0A, b"\x00", allow_disabled=True)
        sender = bytes([0xC2]) + secrets.token_bytes(5)
        command(channel, 0x05, sender[::-1])
        command(channel, 0x06, bytes.fromhex("200020000001000000000000000700"))
        command(channel, 0x08, bytes([len(ads)]) + ads.ljust(31, b"\x00"))
        command(channel, 0x0A, b"\x01")
        time.sleep(hold_seconds)
        command(channel, 0x0A, b"\x00", allow_disabled=True)
    finally:
        channel.close()
