# Changes from arall/sigint

Based on [arall/sigint](https://github.com/arall/sigint) at commit 7147b25 (2026-12-15).

## 2026-12-15

- **Bluetooth drone RemoteID:** real advertisements are now decoded. The message counter was being read as the message header. Direction, speed, altitude and EU category follow ASTM F3411, and unknown values are left out. (`src/parsers/ble/remote_id.py`)
- **Drones in the dashboard, ATAK and the correlator:** each drone and each operator gets its own row with serial, altitude, speed and position, and drones get a trail in ATAK. (`src/web/loaders.py`, `src/web/tailer.py`, `src/utils/tak.py`, `src/utils/correlator.py`, `src/scanners/server.py`)
- **Tests:** the suite runs with the active Python, so it also works on Windows and inside a virtualenv. (`tests/run_tests.py`)
