"""Tuya Beacon v2 (P2) frames used by advertisement-only plugs.

A command is a 26-byte frame carried as a Complete List of 16-bit Service
UUIDs. The advertisement must start with Flags 02 01 06 or the plug ignores it.
Unicast frames encrypt the DP payload with the device localKey and XOR the
ciphertext with the home beaconKey.
"""

from __future__ import annotations

import struct

DELTA = 0x9E3779B9
MASK = 0xFFFFFFFF
FRAME_LEN = 26
FLAGS = b"\x02\x01\x06"
SOURCE = b"\x80\x01"
HEADER_DP_SET = 0x0B
SUBCMD_DP_SET = 0x05
DP_BOOL = 1
SWITCH_DP = 1
ON_PAYLOAD = bytes([SWITCH_DP, (DP_BOOL << 4) | 1, 0x01])
OFF_PAYLOAD = bytes([SWITCH_DP, (DP_BOOL << 4) | 1, 0x00])


def crc8(data: bytes) -> int:
    """CRC-8/SMBUS: polynomial 0x07, init 0, no reflection."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


def _mx(z: int, y: int, total: int, p: int, e: int, key_words: tuple[int, ...]) -> int:
    left = ((z >> 5) ^ (y << 2)) + ((y >> 3) ^ (z << 4))
    right = (total ^ y) + (key_words[(p & 3) ^ e] ^ z)
    return (left ^ right) & MASK


def xxtea_encrypt(block: bytes, key: bytes) -> bytes:
    """XXTEA encrypt one 16-byte block with big-endian word packing."""
    if len(block) != 16 or len(key) != 16:
        raise ValueError("block and key must each be 16 bytes")
    values = list(struct.unpack(">4I", block))
    key_words = struct.unpack(">4I", key)
    total = 0
    z = values[-1]
    for _ in range(19):
        total = (total + DELTA) & MASK
        e = (total >> 2) & 3
        for p in range(3):
            y = values[p + 1]
            values[p] = (values[p] + _mx(z, y, total, p, e, key_words)) & MASK
            z = values[p]
        y = values[0]
        values[-1] = (values[-1] + _mx(z, y, total, 3, e, key_words)) & MASK
        z = values[-1]
    return struct.pack(">4I", *values)


def xxtea_decrypt(block: bytes, key: bytes) -> bytes:
    """XXTEA decrypt one 16-byte block with big-endian word packing."""
    if len(block) != 16 or len(key) != 16:
        raise ValueError("block and key must each be 16 bytes")
    values = list(struct.unpack(">4I", block))
    key_words = struct.unpack(">4I", key)
    total = (19 * DELTA) & MASK
    y = values[0]
    for _ in range(19):
        e = (total >> 2) & 3
        for p in range(3, 0, -1):
            z = values[p - 1]
            values[p] = (values[p] - _mx(z, y, total, p, e, key_words)) & MASK
            y = values[p]
        z = values[-1]
        values[0] = (values[0] - _mx(z, y, total, 0, e, key_words)) & MASK
        y = values[0]
        total = (total - DELTA) & MASK
    return struct.pack(">4I", *values)


def key_bytes(key: str) -> bytes:
    """Tuya keys are 16 ASCII characters or 32 hexadecimal digits."""
    cleaned = key.strip()
    if len(cleaned) == 16:
        encoded = cleaned.encode("ascii")
        if len(encoded) != 16:
            raise ValueError("16-character keys must be ASCII")
        return encoded
    if len(cleaned) == 32:
        try:
            decoded = bytes.fromhex(cleaned)
        except ValueError as err:
            raise ValueError("32-character keys must be hexadecimal") from err
        if len(decoded) != 16:
            raise ValueError("32-character keys must decode to 16 bytes")
        return decoded
    raise ValueError("key must be 16 ASCII characters or 32 hexadecimal digits")


def build_frame(
    src: bytes,
    dst: bytes,
    seq: int,
    payload: bytes,
    local_key: bytes,
    beacon_key: bytes,
    frame_type: int = 1,
    sub_cmd: int = SUBCMD_DP_SET,
) -> bytes:
    """Build a 26-byte P2 frame. CRC is computed before the XOR mask."""
    if len(src) != 2 or len(dst) != 2:
        raise ValueError("source and destination must be 2 bytes")
    if len(payload) > 16:
        raise ValueError("DP payload is longer than 16 bytes")
    if not 0 <= seq <= 0xFFFF:
        raise ValueError("sequence must fit in 16 bits")
    plain = payload.ljust(16, b"\x00")
    middle = src + dst + seq.to_bytes(2, "big") + bytes([sub_cmd, crc8(plain)])
    cipher = xxtea_encrypt(plain, local_key)
    header = ((frame_type << 3) | 3) & 0xFF
    check = crc8(bytes([header & 0xFC]) + middle + cipher)
    masked = bytes(
        cipher_byte ^ mask_byte
        for cipher_byte, mask_byte in zip(cipher, beacon_key, strict=True)
    )
    return bytes([header]) + middle + masked + bytes([check])


def parse_frame(frame: bytes, local_key: bytes, beacon_key: bytes) -> dict | None:
    """Return parsed fields, or None when either CRC fails."""
    if len(frame) != FRAME_LEN:
        return None
    cipher = bytes(
        masked ^ mask_byte
        for masked, mask_byte in zip(frame[9:25], beacon_key, strict=True)
    )
    if crc8(bytes([frame[0] & 0xFC]) + frame[1:9] + cipher) != frame[25]:
        return None
    plain = xxtea_decrypt(cipher, local_key)
    if crc8(plain) != frame[8]:
        return None
    return {
        "header": frame[0],
        "src": frame[1:3],
        "dst": frame[3:5],
        "seq": int.from_bytes(frame[5:7], "big"),
        "sub_cmd": frame[7],
        "payload": plain,
        "pair": bool(frame[0] & 0x80),
        "frame_type": (frame[0] >> 3) & 0x0F,
    }


def advertisement(frame: bytes) -> bytes:
    """31-byte legacy advertisement: Flags, then the frame as AD type 0x03."""
    if len(frame) != FRAME_LEN:
        raise ValueError("P2 frames are 26 bytes")
    return FLAGS + bytes([len(frame) + 1, 0x03]) + frame


def find_frame(adv_data: bytes) -> bytes | None:
    """Extract the 26-byte P2 frame from raw advertising data."""
    index = 0
    while index < len(adv_data):
        size = adv_data[index]
        if size == 0 or index + 1 + size > len(adv_data):
            return None
        if adv_data[index + 1] == 0x03 and size - 1 == FRAME_LEN:
            return adv_data[index + 2 : index + 1 + size]
        index += size + 1
    return None


def recover_beacon_key(frame: bytes, payload: bytes, local_key: bytes) -> bytes:
    """beaconKey is the XOR of the masked ciphertext and XXTEA(known plaintext)."""
    if len(frame) != FRAME_LEN:
        raise ValueError("P2 frames are 26 bytes")
    cipher = xxtea_encrypt(payload.ljust(16, b"\x00"), local_key)
    return bytes(
        cipher_byte ^ masked
        for cipher_byte, masked in zip(cipher, frame[9:25], strict=True)
    )


def build_switch_frame(
    node_id: int,
    seq: int,
    is_on: bool,
    local_key: str,
    beacon_key: str,
    source_id: int = 0x8001,
) -> bytes:
    """Build a unicast DP-set frame from the home source ID to the plug node ID."""
    if not 0 <= node_id <= 0xFFFF:
        raise ValueError("node ID must fit in 16 bits")
    if not 0 <= source_id <= 0xFFFF:
        raise ValueError("source ID must fit in 16 bits")
    return build_frame(
        source_id.to_bytes(2, "big"),
        node_id.to_bytes(2, "big"),
        seq,
        ON_PAYLOAD if is_on else OFF_PAYLOAD,
        key_bytes(local_key),
        key_bytes(beacon_key),
    )


def frame_service_uuids(frame: bytes) -> list[str]:
    """BlueZ ServiceUUIDs that serialize back to the frame bytes on air."""
    if len(frame) != FRAME_LEN:
        raise ValueError("P2 frames are 26 bytes")
    uuids: list[str] = []
    for index in range(0, FRAME_LEN, 2):
        uuid16 = frame[index] | (frame[index + 1] << 8)
        uuids.append(f"0000{uuid16:04x}-0000-1000-8000-00805f9b34fb")
    return uuids


def match_switch_command(frame: bytes, local_key: str) -> dict | None:
    """Recover beaconKey from a captured ON or OFF command for this localKey."""
    local = key_bytes(local_key)
    for payload, is_on in ((ON_PAYLOAD, True), (OFF_PAYLOAD, False)):
        beacon = recover_beacon_key(frame, payload, local)
        parsed = parse_frame(frame, local, beacon)
        if parsed is None:
            continue
        if parsed["sub_cmd"] != SUBCMD_DP_SET:
            continue
        if not parsed["payload"].startswith(payload):
            continue
        parsed["beacon_key"] = beacon
        parsed["is_on"] = is_on
        parsed["node_id"] = int.from_bytes(parsed["dst"], "big")
        parsed["source_id"] = int.from_bytes(parsed["src"], "big")
        return parsed
    return None
