# Changes from arall/sigint

Based on [arall/sigint](https://github.com/arall/sigint) at commit 7147b25 (2026-12-15).

## 2026-12-17

New:

- **Demo:** `sdr.py demo` fills the dashboard, and ATAK with `--tak`, with invented signals or a replayed recording. (`src/scanners/demo.py`)
- **Known devices:** name your own, hide them, and see what is new. (`src/utils/known.py`, `src/utils/entities.py`)
- **Alerts:** rules and zones, shown on the dashboard and sent to ATAK / WinTAK. (`src/utils/alerts.py`, `src/web/static/alerts.js`)
- **Exports:** CSV, KML and a PDF report, from the dashboard or `sdr.py export`. (`src/web/export.py`, `src/web/report.py`)
- **English and Spanish** dashboard, alerts, reports, README and user guide. (`src/web/static/i18n.js`, `docs/guide.md`, `docs/guia.md`)
- **Phones:** the dashboard adapts to narrow screens, and the terminal prints the address to open. (`src/web/static/style.css`, `src/web/server.py`)

Fixed:

- **TAK enrollment** works with TAK Server 5.x and OpenTAKServer, checks the server before sending the password, and needs no `openssl` in the PATH on Windows. (`src/utils/tak.py`, `src/sdr.py`)
- **TAK connection:** the sensor identifies itself first, reads what the server sends, notices a lost connection and reconnects. Names with `&` or `<` no longer break an event. (`src/utils/tak.py`)
- **Commands that need no radio** no longer ask for one. (`src/sdr.py`)
- **Server on Windows:** starts, skipping the captures that only exist on Linux. (`src/scanners/server.py`)
- **HackRF and in-process captures** also reach TAK. (`src/scanners/server.py`)
- **Dashboard:** names heard over the air can no longer inject code into the page, TPMS rows from the native decoder show up, a map popup stays open while the map refreshes, and the map is no longer cut at 50 items. (`src/web/static/app.js`, `src/web/loaders.py`)

## 2026-12-15

- **Bluetooth drone RemoteID:** real advertisements are now decoded. The message counter was being read as the message header. Direction, speed, altitude and EU category follow ASTM F3411, and unknown values are left out. (`src/parsers/ble/remote_id.py`)
- **Drones in the dashboard, ATAK and the correlator:** each drone and each operator gets its own row with serial, altitude, speed and position, and drones get a trail in ATAK. (`src/web/loaders.py`, `src/web/tailer.py`, `src/utils/tak.py`, `src/utils/correlator.py`, `src/scanners/server.py`)
- **Tests:** the suite runs with the active Python, so it also works on Windows and inside a virtualenv. (`tests/run_tests.py`)
