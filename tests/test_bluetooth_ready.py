"""Checks for the Bluetooth readiness decision."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components" / "tuya_beacon_plug"))

from bluetooth_ready import BluetoothFacts, bluetooth_problem


def _facts(**overrides: object) -> BluetoothFacts:
    values = {
        "integration_loaded": True,
        "manager_ready": True,
        "scanner_count": 1,
        "local_scanner_count": 1,
        "local_connectable_count": 1,
        "degraded": False,
        "can_advertise": True,
    }
    values.update(overrides)
    return BluetoothFacts(**values)  # type: ignore[arg-type]


class BluetoothReadyTests(unittest.TestCase):
    def test_ready_when_local_adapter_can_advertise(self) -> None:
        self.assertIsNone(bluetooth_problem(_facts()))

    def test_complains_when_bluetooth_is_not_loaded(self) -> None:
        self.assertEqual(
            bluetooth_problem(_facts(integration_loaded=False, manager_ready=False)),
            "bluetooth_not_loaded",
        )

    def test_complains_when_no_scanners_exist(self) -> None:
        self.assertEqual(
            bluetooth_problem(
                _facts(
                    scanner_count=0,
                    local_scanner_count=0,
                    local_connectable_count=0,
                )
            ),
            "bluetooth_no_scanners",
        )

    def test_complains_when_only_remote_proxies_exist(self) -> None:
        self.assertEqual(
            bluetooth_problem(
                _facts(
                    scanner_count=2, local_scanner_count=0, local_connectable_count=0
                )
            ),
            "bluetooth_no_local_adapter",
        )

    def test_complains_when_local_adapter_is_not_connectable(self) -> None:
        self.assertEqual(
            bluetooth_problem(_facts(local_connectable_count=0)),
            "bluetooth_local_not_connectable",
        )

    def test_complains_when_adapter_is_degraded_or_cannot_advertise(self) -> None:
        self.assertEqual(bluetooth_problem(_facts(degraded=True)), "bluetooth_degraded")
        self.assertEqual(
            bluetooth_problem(_facts(can_advertise=False)),
            "bluetooth_cannot_advertise",
        )


if __name__ == "__main__":
    unittest.main()
