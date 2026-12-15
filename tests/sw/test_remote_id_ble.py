"""
Tests for parsers/ble/remote_id.py.

PACK is a Bluetooth 5 advertisement from the Open Drone ID sample capture
odid_bt5_lr_sample.pcapng (https://github.com/opendroneid/wireshark-dissector,
Apache-2.0), cut after its fifth message. The other frames are built with the
encoding rules of opendroneid-core-c.

Run:
    python3 tests/sw/test_remote_id_ble.py
"""

import json
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))

PACK = bytes.fromhex(
    "8516faff0d41f01905001253534556544647393337303030373000000000000000001023b5ff7e0000000000000000"
    "62070000cf07005000000100300044726f6e652049442064656d6f0000000000000000000040040000000000000000"
    "010000000000001100000000000000500046494e38376173747264676531326b78797a3800000000"
)
MESSAGES = [PACK[9 + i * 25:9 + (i + 1) * 25] for i in range(5)]
BASIC_ID, SYSTEM = MESSAGES[0], MESSAGES[3]
MAC = "aa:bb:cc:dd:ee:ff"


class _Log:
    def __init__(self):
        self.rows = []

    def log(self, detection):
        self.rows.append(detection)


def _parser():
    from parsers.ble.remote_id import DroneRegistry, RemoteIDParser
    log = _Log()
    return RemoteIDParser(log, drone_registry=DroneRegistry()), log


def _legacy(message, counter):
    """Bluetooth 4 advertisement: app code, counter, one 25-byte message."""
    return bytes([0x1E, 0x16, 0xFA, 0xFF, 0x0D, counter]) + message


def _location(direction=90, east_west=0, speed=40, mult=0, vertical=4,
              lat=40.4, lon=-3.7, altitude=3400):
    flags = 0x20 | east_west << 1 | mult
    return struct.pack("<BBBBbiiHHHBBHBB", 0x10, flags, direction, speed,
                       vertical, round(lat * 1e7), round(lon * 1e7),
                       altitude, altitude, altitude, 0, 0, 0, 0, 0)


def _decode(message):
    from parsers.ble.remote_id import _parse_message
    return _parse_message(message[0] >> 4, message[1:])


def _send(parser, *frames):
    for frame in frames:
        parser.handle_frame((MAC, 0, frame, -50))


def test_message_pack():
    parser, log = _parser()
    _send(parser, PACK)
    assert len(log.rows) == 1
    meta = json.loads(log.rows[0].metadata)
    assert log.rows[0].channel == "SSEVTFG93700070"
    assert meta["ua_type"] == "Helicopter/Multirotor"
    assert meta["operator_id"] == "FIN87astrdge12kxyz8"
    assert meta["self_id"]["text"] == "Drone ID demo"
    assert meta["system"]["classification"] == "EU Open"


def test_unknown_values_are_left_out():
    parser, log = _parser()
    _send(parser, PACK)
    meta = json.loads(log.rows[0].metadata)
    for key in ("latitude", "direction_deg", "speed_ms", "vert_speed_ms",
                "geodetic_alt_m"):
        assert key not in meta, f"{key}={meta.get(key)}"


def test_message_counter_is_not_part_of_the_message():
    for counter in (0x00, 0x1F, 0xF3, 0xFF):
        parser, log = _parser()
        _send(parser, _legacy(BASIC_ID, counter))
        assert [r.channel for r in log.rows] == ["SSEVTFG93700070"], hex(counter)


def test_legacy_messages_are_merged():
    parser, log = _parser()
    _send(parser, _legacy(_location(), 0))
    assert log.rows == [], "logged before the drone ID was known"
    _send(parser, _legacy(BASIC_ID, 1))
    assert len(log.rows) == 1
    assert log.rows[0].channel == "SSEVTFG93700070"
    assert abs(log.rows[0].latitude - 40.4) < 1e-6


def test_drone_without_id_is_logged_under_its_mac():
    from parsers.ble import remote_id
    parser, log = _parser()
    _send(parser, _legacy(_location(), 0))
    parser._pending[MAC]["first_seen"] -= remote_id.ID_WAIT
    _send(parser, _legacy(_location(), 1))
    assert [r.channel for r in log.rows] == [MAC]


def test_lost_position_is_not_kept():
    parser, log = _parser()
    _send(parser, _legacy(BASIC_ID, 0), _legacy(_location(), 1))
    parser._registry._drones["SSEVTFG93700070"]["last_logged"] = 0
    _send(parser, _legacy(MESSAGES[1], 2))
    assert log.rows[-1].latitude is None


def test_direction():
    assert _decode(_location(direction=90))["direction_deg"] == 90
    assert _decode(_location(direction=90, east_west=1))["direction_deg"] == 270
    assert "direction_deg" not in _decode(_location(direction=181, east_west=1))


def test_speed():
    assert _decode(_location(speed=40))["speed_ms"] == 10.0
    assert _decode(_location(speed=255))["speed_ms"] == 63.75
    assert _decode(_location(speed=22, mult=1))["speed_ms"] == 80.25
    assert "speed_ms" not in _decode(_location(speed=255, mult=1))
    assert _decode(_location(vertical=-4))["vert_speed_ms"] == -2.0
    assert "vert_speed_ms" not in _decode(_location(vertical=126))


def test_altitude():
    assert _decode(_location(altitude=3400))["geodetic_alt_m"] == 700.0
    assert "geodetic_alt_m" not in _decode(_location(altitude=0))


def test_classification_outside_the_eu():
    message = bytearray(SYSTEM)
    message[1] = 0
    assert _decode(bytes(message))["classification"] == "Undeclared"


def test_truncated_frames_are_ignored():
    parser, log = _parser()
    for size in range(5, 33):
        body = PACK[1:size]
        _send(parser, bytes([len(body)]) + body)
    assert log.rows == []


# --- runner ---------------------------------------------------------------

if __name__ == "__main__":
    import traceback
    tests = [v for k, v in globals().items()
             if k.startswith("test_") and callable(v)]
    passed = failed = 0
    for t in tests:
        try:
            t()
            print(f"  PASS  {t.__name__}")
            passed += 1
        except Exception:
            print(f"  FAIL  {t.__name__}")
            traceback.print_exc()
            failed += 1
    print(f"\n  {passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
