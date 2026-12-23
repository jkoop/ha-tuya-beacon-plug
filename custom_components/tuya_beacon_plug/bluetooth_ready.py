"""Check that Home Assistant Bluetooth is ready for Beacon plug control."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

ISSUE_BLUETOOTH_NOT_READY = "bluetooth_not_ready"

PROBLEM_MESSAGES = {
    "bluetooth_not_loaded": (
        "The Home Assistant Bluetooth integration is not loaded. "
        "Add Bluetooth under Settings → Devices & services, then confirm "
        "Settings → Connectivity shows Bluetooth."
    ),
    "bluetooth_no_scanners": (
        "Home Assistant has no Bluetooth scanners. The local adapter is not "
        "available to HA. For Container installs, mount /run/dbus and give the "
        "container Bluetooth permissions, then add the Bluetooth integration."
    ),
    "bluetooth_no_local_adapter": (
        "Home Assistant only has remote Bluetooth proxies. Tuya Beacon Plug "
        "needs a local adapter on the HA host so it can advertise commands."
    ),
    "bluetooth_local_not_connectable": (
        "The local Bluetooth adapter is present but not connectable. "
        "Beacon commands need an adapter that can advertise."
    ),
    "bluetooth_degraded": (
        "The local Bluetooth adapter is in degraded mode, usually because the "
        "container is missing NET_ADMIN and NET_RAW. Raw advertisements needed "
        "for training will be missing until those permissions are added and "
        "the container is recreated."
    ),
    "bluetooth_cannot_advertise": (
        "Home Assistant cannot reach a BlueZ adapter that supports LE "
        "advertising. Mount the host D-Bus socket into the container and "
        "confirm the host Bluetooth service is running."
    ),
}


@dataclass(frozen=True)
class BluetoothFacts:
    """Snapshot of the Bluetooth state this integration requires."""

    integration_loaded: bool
    manager_ready: bool
    scanner_count: int
    local_scanner_count: int
    local_connectable_count: int
    degraded: bool
    can_advertise: bool


def bluetooth_problem(facts: BluetoothFacts) -> str | None:
    """Return a problem key when the required Bluetooth state is missing."""
    if not facts.integration_loaded or not facts.manager_ready:
        return "bluetooth_not_loaded"
    if facts.scanner_count < 1:
        return "bluetooth_no_scanners"
    if facts.local_scanner_count < 1:
        return "bluetooth_no_local_adapter"
    if facts.local_connectable_count < 1:
        return "bluetooth_local_not_connectable"
    if facts.degraded:
        return "bluetooth_degraded"
    if not facts.can_advertise:
        return "bluetooth_cannot_advertise"
    return None


def bluetooth_problem_message(problem: str) -> str:
    """Return the user-facing complaint for a Bluetooth problem key."""
    return PROBLEM_MESSAGES.get(
        problem,
        "Home Assistant Bluetooth is not ready for Tuya Beacon Plug.",
    )


async def async_collect_bluetooth_facts(hass: HomeAssistant) -> BluetoothFacts:
    """Read the current HA Bluetooth scanners, repairs, and BlueZ advertiser."""
    from homeassistant.helpers import issue_registry as ir

    integration_loaded = "bluetooth" in hass.config.components
    manager_ready = False
    scanner_count = 0
    local_scanner_count = 0
    local_connectable_count = 0
    degraded = False
    if integration_loaded:
        try:
            scanners = _current_scanners(hass)
            manager_ready = True
            scanner_count = len(scanners)
            for scanner in scanners:
                adapter = str(getattr(scanner, "adapter", "") or "")
                source = str(getattr(scanner, "source", "") or "")
                scanner_name = type(scanner).__name__
                is_local = scanner_name in {"HaScanner", "HaScannerMgmt"} or (
                    adapter.startswith("hci") and adapter != source
                )
                if not is_local:
                    continue
                local_scanner_count += 1
                if getattr(scanner, "connectable", False):
                    local_connectable_count += 1
            try:
                from habluetooth import get_manager

                checker = getattr(get_manager(), "is_operating_degraded", None)
                degraded = bool(checker()) if callable(checker) else False
            except Exception as err:  # noqa: BLE001 - degraded mode is also visible as a repair
                _LOGGER.debug("Bluetooth degraded-mode check failed: %s", err)
                degraded = False
        except Exception as err:  # noqa: BLE001 - missing manager means Bluetooth is not ready
            _LOGGER.debug("Bluetooth manager is not ready: %s", err)
            manager_ready = False

    if not degraded:
        registry = ir.async_get(hass)
        for issue in registry.issues.values():
            if issue.domain == "bluetooth" and "missing_permissions" in issue.issue_id:
                degraded = True
                break

    can_advertise = await _async_bluez_can_advertise()
    return BluetoothFacts(
        integration_loaded=integration_loaded,
        manager_ready=manager_ready,
        scanner_count=scanner_count,
        local_scanner_count=local_scanner_count,
        local_connectable_count=local_connectable_count,
        degraded=degraded,
        can_advertise=can_advertise,
    )


async def async_bluetooth_problem(hass: HomeAssistant) -> str | None:
    """Return the current Bluetooth problem key, or None when ready."""
    facts = await async_collect_bluetooth_facts(hass)
    problem = bluetooth_problem(facts)
    if problem:
        _LOGGER.warning(
            "Bluetooth is not ready: %s", bluetooth_problem_message(problem)
        )
    return problem


def async_set_bluetooth_issue(hass: HomeAssistant, problem: str | None) -> None:
    """Create or clear the repair that complains about Bluetooth state."""
    from homeassistant.helpers import issue_registry as ir

    from .const import DOMAIN

    if problem is None:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_BLUETOOTH_NOT_READY)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_BLUETOOTH_NOT_READY,
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=ISSUE_BLUETOOTH_NOT_READY,
        translation_placeholders={"detail": bluetooth_problem_message(problem)},
    )


def _current_scanners(hass: HomeAssistant) -> list[Any]:
    """Return active HA Bluetooth scanners, including older Core releases."""
    from homeassistant.components import bluetooth

    list_scanners = getattr(bluetooth, "async_current_scanners", None)
    if callable(list_scanners):
        return list(list_scanners(hass))
    from habluetooth import get_manager

    manager = get_manager()
    current = getattr(manager, "async_current_scanners", None)
    if callable(current):
        return list(current())
    scanner_count = bluetooth.async_scanner_count(hass, connectable=False)
    scanners: list[Any] = []
    for info in bluetooth.async_discovered_service_info(hass, connectable=False):
        scanner = bluetooth.async_scanner_by_source(hass, info.source)
        if scanner is not None and scanner not in scanners:
            scanners.append(scanner)
        if len(scanners) >= scanner_count:
            break
    if scanner_count and not scanners:
        raise RuntimeError("Bluetooth scanners are registered but cannot be listed")
    return scanners


async def _async_bluez_can_advertise() -> bool:
    """Return True when BlueZ exposes an adapter that supports LE advertising."""
    try:
        from dbus_fast import BusType
        from dbus_fast.aio import MessageBus
    except ImportError:
        return False

    bus = None
    try:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        introspection = await bus.introspect("org.bluez", "/")
        proxy = bus.get_proxy_object("org.bluez", "/", introspection)
        manager = proxy.get_interface("org.freedesktop.DBus.ObjectManager")
        objects = await manager.call_get_managed_objects()
        for interfaces in objects.values():
            if (
                "org.bluez.LEAdvertisingManager1" in interfaces
                and "org.bluez.Adapter1" in interfaces
            ):
                return True
        return False
    except Exception as err:  # noqa: BLE001 - any D-Bus failure means advertising is unavailable
        _LOGGER.debug("BlueZ advertising check failed: %s", err)
        return False
    finally:
        if bus is not None:
            bus.disconnect()
