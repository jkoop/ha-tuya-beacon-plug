"""Byte-exact checks against published Tuya Beacon P2 vectors."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components" / "tuya_beacon_plug"))

import protocol


class ProtocolTests(unittest.TestCase):
    def test_crc8_check_value(self) -> None:
        self.assertEqual(protocol.crc8(b"123456789"), 0xF4)

    def test_xxtea_round_trip_vector(self) -> None:
        key = bytes.fromhex("0123456789abcdeffedcba9876543210")
        plain = bytes.fromhex("00112233445566778899aabbccddeeff")
        cipher = bytes.fromhex("2cb628af2b144a8d17eb1e3d83d1b56f")
        self.assertEqual(protocol.xxtea_encrypt(plain, key), cipher)
        self.assertEqual(protocol.xxtea_decrypt(cipher, key), plain)

    def test_published_unicast_on_frame(self) -> None:
        local_key = protocol.key_bytes("abcdefghijklmnop")
        beacon_key = protocol.key_bytes("00112233445566778899aabbccddeeff")
        payload = protocol.ON_PAYLOAD + bytes([3, 0x24]) + (500).to_bytes(4, "big")
        frame = protocol.build_frame(
            b"\x80\x01",
            b"\x00\x02",
            0x0123,
            payload,
            local_key,
            beacon_key,
        )
        self.assertEqual(
            frame.hex(), "0b8001000201230565fd940f46363fa6f45cd1a88a8e1bc25887"
        )
        parsed = protocol.parse_frame(frame, local_key, beacon_key)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["seq"], 0x0123)
        self.assertEqual(parsed["dst"], b"\x00\x02")
        self.assertTrue(parsed["payload"].startswith(payload))

    def test_switch_payloads_and_advertisement(self) -> None:
        self.assertEqual(protocol.ON_PAYLOAD, bytes.fromhex("011101"))
        self.assertEqual(protocol.OFF_PAYLOAD, bytes.fromhex("011100"))
        frame = protocol.build_switch_frame(
            2, 0x0123, True, "abcdefghijklmnop", "00112233445566778899aabbccddeeff"
        )
        adv = protocol.advertisement(frame)
        self.assertEqual(adv[:3], b"\x02\x01\x06")
        self.assertEqual(adv[3:5], b"\x1b\x03")
        self.assertEqual(protocol.find_frame(adv), frame)
        uuids = protocol.frame_service_uuids(frame)
        self.assertEqual(len(uuids), 13)
        rebuilt = bytearray()
        for uuid in uuids:
            uuid16 = int(uuid[4:8], 16)
            rebuilt.append(uuid16 & 0xFF)
            rebuilt.append(uuid16 >> 8)
        self.assertEqual(bytes(rebuilt), frame)

    def test_recover_beacon_key_from_on_and_off(self) -> None:
        local = "abcdefghijklmnop"
        beacon = "00112233445566778899aabbccddeeff"
        on_frame = protocol.build_switch_frame(0x00AB, 9, True, local, beacon)
        off_frame = protocol.build_switch_frame(0x00AB, 10, False, local, beacon)
        on_match = protocol.match_switch_command(on_frame, local)
        off_match = protocol.match_switch_command(off_frame, local)
        self.assertIsNotNone(on_match)
        self.assertIsNotNone(off_match)
        assert on_match is not None and off_match is not None
        self.assertEqual(on_match["beacon_key"].hex(), beacon)
        self.assertEqual(off_match["beacon_key"].hex(), beacon)
        self.assertEqual(on_match["node_id"], 0x00AB)
        self.assertTrue(on_match["is_on"])
        self.assertFalse(off_match["is_on"])
        self.assertIsNone(protocol.match_switch_command(on_frame, "ponmlkjihgfedcba"))

    def test_match_and_build_with_home_source_id(self) -> None:
        local = "abcdefghijklmnop"
        beacon = "00112233445566778899aabbccddeeff"
        source_id = 0x64B8
        on_frame = protocol.build_switch_frame(2, 26, True, local, beacon, source_id)
        off_frame = protocol.build_switch_frame(2, 27, False, local, beacon, source_id)
        on_match = protocol.match_switch_command(on_frame, local)
        off_match = protocol.match_switch_command(off_frame, local)
        self.assertIsNotNone(on_match)
        self.assertIsNotNone(off_match)
        assert on_match is not None and off_match is not None
        self.assertEqual(on_match["source_id"], source_id)
        self.assertEqual(off_match["source_id"], source_id)
        self.assertEqual(on_match["node_id"], 2)
        self.assertEqual(on_match["beacon_key"].hex(), beacon)
        self.assertTrue(on_match["is_on"])
        self.assertFalse(off_match["is_on"])
        default_frame = protocol.build_switch_frame(2, 26, True, local, beacon)
        self.assertEqual(default_frame[1:3], protocol.SOURCE)
        self.assertEqual(on_frame[1:3], source_id.to_bytes(2, "big"))


if __name__ == "__main__":
    unittest.main()
