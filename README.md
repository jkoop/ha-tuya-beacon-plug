# Tuya Beacon Plug

Local Home Assistant control for Tuya Beacon advertisement plugs, including Globe Beacon sockets that were moved onto a Tuya app. Commands leave the Home Assistant Bluetooth adapter as BLE advertisements. There is no Tuya cloud call, no GATT connection, and no Tuya gateway at switch time.

## What this controls

These plugs speak Tuya Beacon v2 (P2). The phone, and this integration, broadcast a 26-byte command frame. The plug listens and switches. It does not need to stay connected.

This is not the official Tuya integration, LocalTuya, or `ha_tuya_ble`. Those paths expect cloud access, a Wi-Fi local key, or a GATT Tuya BLE device.

## Requirements

- Home Assistant 2025.4 or newer, with the Bluetooth integration enabled
- A local Bluetooth adapter that can advertise, attached to the Home Assistant host
- The plug already paired in a Tuya app, with its current `local_key`
- The phone nearby for a one-time training step, unless you already know `beaconKey` and the plug node ID

Home Assistant Container needs host networking and the host BlueZ D-Bus socket. ESPHome Bluetooth proxies can help with scanning; they cannot transmit these command advertisements.

## Keys

The Tuya device JSON contains `local_key`, `mac`, `uuid`, and `id`. It does not contain `beaconKey` or the 16-bit node ID. Training recovers those two values from genuine phone ON and OFF advertisements.

Do not factory-reset or re-pair a plug after you have copied the local key. Pairing rotates `local_key`.

Never paste keys into issues, logs, or this repository.

## Install

1. Copy `custom_components/tuya_beacon_plug` into the Home Assistant `custom_components` directory, or add this repository to HACS as a custom integration.
2. Restart Home Assistant.
3. Confirm **Settings → Connectivity** shows **Bluetooth** and a local adapter. The integration refuses setup if Bluetooth is missing, degraded, or unable to advertise.
4. Open **Settings → Devices & services → Add integration → Tuya Beacon Plug**.
5. Enter the plug name, Bluetooth MAC, and local key.
6. When asked to train, turn that plug off and then on in the Tuya app, with the phone near Home Assistant, then submit.
7. Repeat for each plug.

If training cannot hear raw advertisements, enter `beaconKey` and the node ID manually.

## Behaviour

- Switch state is assumed. P2 DP set does not require an acknowledgement.
- The integration keeps one sequence counter per `beaconKey` and stores it across restarts.
- Using the phone app after setup is fine. Heard phone commands move the counter forward and update the assumed switch state.
- Each command is advertised for two seconds from source `0x8001`.

## Protocol notes

The on-air advertisement is:

```
02 01 06 1B 03 <26-byte P2 frame>
```

Unicast frames encrypt the DP payload with XXTEA under the device local key, then XOR that ciphertext with the home beacon key. Category `cz` sockets are switched with DP 1 as a bool: `01 11 01` for on and `01 11 00` for off.

The codec is checked against published P2 test vectors. These Globe plugs have not yet been packet-verified on hardware; if a plug ignores a correct-looking command, capture a phone advertisement and compare it with the frame layout in `custom_components/tuya_beacon_plug/protocol.py`.

## Development

```bash
python3 tests/test_protocol.py -v
python3 tests/test_bluetooth_ready.py -v
python3 -m compileall -q custom_components tests
```
