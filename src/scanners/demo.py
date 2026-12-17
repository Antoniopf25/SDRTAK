"""
Demo: feeds the dashboard (and ATAK, with --tak) without any radio.

Two sources:
  - an invented scene: aircraft, vessels, drones, phones, radios... moving
    around a point, scripted so that the alerts fire within the first minutes;
  - a recorded detections.db, replayed at its own pace as if it were live.

Everything goes to its own directory, emptied on each start, so the real
recordings are never touched. Names are marked DEMO, and markers sent to ATAK
carry a "[DEMO]" prefix.
"""

import json
import math
import os
import random
import shutil
import sqlite3
import struct
import sys
import time
import wave
from datetime import datetime

from utils import db as _db
from utils import known
from utils.ap_db import ApDB
from utils.logger import SignalDetection, SignalLogger
from utils.persona_db import PersonaDB

# What a previous demo may have left in the directory
_OWN_FILES = ("detections.db", "detections.db-wal", "detections.db-shm",
              "devices.db", "devices.db-wal", "devices.db-shm",
              "server_info.json", "position_overrides.json",
              "known_devices.json", "alert_rules.json")

MAX_PAUSE_S = 5.0    # silences in a recording are shortened to this


def run_demo(output_dir, port, db=None, session=None, speed=1.0,
             center=(39.4441, -0.3160), lang="es", tak_client=None):
    from web.server import print_addresses, start_web_server_background

    if speed <= 0:
        sys.exit("Error: --speed must be above 0")
    if db and not os.path.isfile(db):
        sys.exit(f"Error: {db} does not exist")
    if db and os.path.abspath(os.path.dirname(db)) == os.path.abspath(output_dir):
        sys.exit("Error: that is the demo's own directory, which is emptied on "
                 "start. Copy the recording somewhere else first.")
    _prepare(output_dir, lang)
    if tak_client:
        tak_client.tag = "[DEMO]"

    logger = SignalLogger(output_dir, signal_type="demo", device_id="demo",
                          min_snr_db=0, session_kind="demo",
                          session_label=os.path.basename(db) if db else "DEMO")
    logger.start()
    if tak_client:
        logger.on_detection = tak_client.send_detection

    if db:
        _write_info(output_dir, None, f"replay: {os.path.basename(db)}")
        source = replay(logger, output_dir, db, session, speed)
    else:
        _write_info(output_dir, center, "invented signals")
        scene = Scene(logger, output_dir, center, lang)
        # An hour of past activity, so charts and reports aren't empty
        logger.on_detection = None
        scene.history()
        if tak_client:
            logger.on_detection = tak_client.send_detection
        source = scene.play(speed)

    if not start_web_server_background(output_dir, port, tak_client=tak_client):
        sys.exit(1)
    print("\n[DEMO] " + (f"Replaying {db}" if db else "Invented signals, none of this is real"))
    print_addresses(port, prefix="[DEMO]")
    print("[DEMO] " + ("Sending to ATAK, marked [DEMO]" if tak_client
                       else "Not sending to ATAK (add --tak before 'demo' to do it)"))
    print("[DEMO] Ctrl+C to stop\n")
    try:
        for _ in source:
            pass
        print("[DEMO] Recording finished. The dashboard stays open, Ctrl+C to stop.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[DEMO] Stopped")
    finally:
        logger.stop()
        if tak_client:
            tak_client.close()


def _prepare(output_dir, lang):
    """Empty the demo directory of what an earlier demo left there."""
    os.makedirs(output_dir, exist_ok=True)
    try:
        for name in _OWN_FILES:
            path = os.path.join(output_dir, name)
            if os.path.exists(path):
                os.remove(path)
        shutil.rmtree(os.path.join(output_dir, "audio"), ignore_errors=True)
    except PermissionError:
        sys.exit("Error: another demo is already running")
    with open(os.path.join(output_dir, "alert_rules.json"), "w") as f:
        json.dump({"lang": lang}, f)


def _write_info(output_dir, center, what):
    info = {"demo": True, "started": datetime.now().isoformat(), "captures": [
        {"name": "demo", "type": "demo", "device": what, "status": "running"}]}
    if center:
        info["server_position"] = {"lat": center[0], "lon": center[1]}
    with open(os.path.join(output_dir, "server_info.json"), "w") as f:
        json.dump(info, f)


# --- recorded --------------------------------------------------------------

def replay(logger, output_dir, db, session=None, speed=1.0):
    """Write a recording's detections again, stamped now, at their own pace.
    Yields after each one."""
    folder = os.path.dirname(os.path.abspath(db))
    devices = os.path.join(folder, "devices.db")
    if os.path.exists(devices):
        with sqlite3.connect(f"file:{devices}?mode=ro", uri=True) as src, \
                sqlite3.connect(os.path.join(output_dir, "devices.db")) as dst:
            src.backup(dst)
        src.close()
        dst.close()
    conn = _db.connect(db, readonly=True)
    texts = _db.get_transcripts(conn)
    where = "WHERE session_id = ?" if session is not None else ""
    rows = conn.execute(f"SELECT * FROM detections {where} ORDER BY ts_epoch, id",
                        (session,) if session is not None else ())
    last = None
    for r in rows:
        if last is not None and r["ts_epoch"] > last:
            time.sleep(min(r["ts_epoch"] - last, MAX_PAUSE_S) / speed)
        last = r["ts_epoch"]
        audio = os.path.basename(r["audio_file"] or "")
        source = os.path.join(folder, "audio", audio)
        if audio.endswith(".wav") and os.path.exists(source):
            os.makedirs(os.path.join(output_dir, "audio"), exist_ok=True)
            shutil.copy(source, os.path.join(output_dir, "audio", audio))
            if texts.get(audio):
                logger.log_transcript(audio, texts[audio])
        logger.log(SignalDetection(
            timestamp=datetime.now().isoformat(), signal_type=r["signal_type"],
            frequency_hz=r["frequency_hz"], power_db=r["power_db"],
            noise_floor_db=r["noise_floor_db"], snr_db=r["snr_db"],
            channel=r["channel"], latitude=r["latitude"], longitude=r["longitude"],
            device_id=r["device_id"], audio_file=r["audio_file"],
            metadata=r["metadata"] or ""))
        yield
    conn.close()


# --- invented --------------------------------------------------------------

_WORDS = {
    "es": {
        "my_drone": "Mi dron (demo)", "my_phone": "Mi móvil (demo)",
        "my_car": "Mi coche (demo)", "my_wifi": "Mi router (demo)",
        "ships": ("DEMO PESQUERO", "DEMO MERCANTE", "DEMO VELERO", "DEMO PRACTICO"),
        "voice": ("demostración, uno, dos, tres", "esto es una prueba de la demostración",
                  "recibido, cambio y corto"),
        "pager": "DEMO aviso de prueba",
    },
    "en": {
        "my_drone": "My drone (demo)", "my_phone": "My phone (demo)",
        "my_car": "My car (demo)", "my_wifi": "My router (demo)",
        "ships": ("DEMO TRAWLER", "DEMO CARGO", "DEMO SAILBOAT", "DEMO PILOT"),
        "voice": ("demonstration, one, two, three", "this is a demo transmission",
                  "received, over and out"),
        "pager": "DEMO test page",
    },
}


class Scene:
    """Invented traffic around a point. `cycle` seconds long, then repeats."""

    CYCLE_S = 900
    HISTORY_S = 3600

    def __init__(self, logger, output_dir, center, lang="es"):
        self.logger = logger
        self.output_dir = output_dir
        self.lat, self.lon = center
        self.words = _WORDS[lang]
        self.random = random.Random(7)
        self.when = None
        os.makedirs(os.path.join(output_dir, "audio"), exist_ok=True)
        _write_beeps(os.path.join(output_dir, "audio", "demo.wav"))
        self._devices()

    def history(self, step=20):
        """Sparse past activity, without the scripted events."""
        start = time.time() - self.HISTORY_S
        for t in range(0, self.HISTORY_S, step):
            self.when = start + t
            self._traffic(t, every=3)
        self.when = None

    def play(self, speed=1.0):
        """One tick per second of scene, forever."""
        t = 0
        while True:
            started = time.time()
            # Carry on from where the history left everybody
            self._traffic(self.HISTORY_S + t, every=1)
            self._events(t % self.CYCLE_S)
            yield t
            t += 1
            time.sleep(max(0.0, 1.0 / speed - (time.time() - started)))

    # -- the script --

    def _events(self, t):
        # An unknown drone comes in from 4 km away and enters the 2 km zone
        # after about a minute and a half, circles, and leaves.
        if 15 <= t < 330:
            if t < 135:
                distance, bearing = 4000 - (t - 15) * 25, 40
            else:
                distance, bearing = 1000, 40 + (t - 135) * 1.5
            if t >= 270:
                distance = 1000 + (t - 270) * 60
            self._drone("DEMO-DRON-01", distance, bearing, 60, 25, pilot=(3200, 38))
        # The user's own drone, marked as known: no alert
        if 60 <= t < 500:
            self._drone("DEMO-MIO-02", 250, t * 2, 40, 8, pilot=(20, 0))
        # Control link of a home-built drone
        if 200 <= t < 260 and t % 10 == 0:
            self._log("DroneCtrl", 868.1e6, -62, "868.1", {
                "protocol": "ELRS", "drone_type": "ELRS 868"})
        # Interference on the GPS band, and a fake WiFi network
        if t in (240, 250, 260):
            self._log("jamming", 1575.42e6, -58, "GPS L1", {
                "baseline_db": -92.0, "observed_db": -58.0, "elevation_db": 34.0,
                "flatness": 0.91, "bandwidth_hz": 2e6, "duration_s": t - 230,
                "ongoing": t < 260}, floor=-92)
        if t == 300:
            self._log("WiFi-EvilTwin", 2437e6, -51, "CH6", {
                "ssid": "DEMO-WIFI", "ref_bssid": "02:de:00:00:00:01",
                "new_bssid": "06:de:00:00:00:99", "ref_crypto": "WPA2-PSK",
                "new_crypto": "Open", "crypto_mismatch": True,
                "manufacturer_mismatch": False}, device="06:de:00:00:00:99")
        if t == 320:
            self._log("WiFi-Deauth", 2437e6, -55, "CH6", {
                "src": "06:de:00:00:00:99", "count_in_window": 42,
                "window_seconds": 10, "broadcast": True, "reasons": ["7"]},
                device="06:de:00:00:00:99")

    def _traffic(self, t, every):
        """Regular traffic at second t. `every` stretches the intervals."""
        def due(seconds, offset=0):
            return every > 1 or t % seconds == offset
        if due(2):
            self._aircraft(t)
        if due(6, 1):
            self._vessels(t)
        if due(5, 2):
            self._phones(t)
        if due(20, 3):
            self._vehicles(t)
        if due(45, 4):
            self._radio(t)

    def _aircraft(self, t):
        # (address, callsign, altitude ft, speed kt, heading, start north/east km)
        for icao, callsign, alt, speed, heading, north, east in (
                ("de0001", "DEMO101", 34000, 450, 60, -60, -90),
                ("de0002", "DEMO202", 12000, 280, 250, 25, 70),
                ("de0003", "DEMO303", 4500, 180, 340, -45, 15),
                ("de0004", "DEMO404", 2200, 95, 120, 18, -25)):
            # Back and forth along the line, so nobody flies off the map
            length = 2 * math.hypot(north, east) * 1000
            along = (t * speed * 0.514) % (2 * length)
            back = along > length
            if back:
                along = 2 * length - along
            h = math.radians(heading)
            lat, lon = self._at(north * 1000 + along * math.cos(h),
                                east * 1000 + along * math.sin(h))
            # DEMO303 declares an emergency for a while in each cycle
            emergency = self.when is None and icao == "de0003" and 400 <= t % self.CYCLE_S < 520
            self._log("ADS-B", 1090e6, -18, icao, {
                "icao": icao, "callsign": callsign, "altitude": alt, "speed": speed,
                "heading": (heading + 180) % 360 if back else heading,
                "vertical_rate": 0, "squawk": "7700" if emergency else "1000",
                "category": "A3", "on_ground": False,
                "emergency": "general" if emergency else ""}, lat, lon, floor=-60)

    def _vessels(self, t):
        kinds = (("Fishing", 5, "Under way using engine"), ("Cargo", 12, "Under way using engine"),
                 ("Sailing", 4, "Under way sailing"), ("Pilot vessel", 9, "Under way using engine"))
        for i, (name, (kind, speed, status)) in enumerate(zip(self.words["ships"], kinds)):
            # Ellipses out at sea, east of the centre
            radius = 900 + 700 * i
            angle = t * speed * 0.514 / radius + i * 1.7
            lat, lon = self._at(radius * math.sin(angle), 4500 + 1500 * i + radius * math.cos(angle))
            heading = (360 - math.degrees(angle)) % 360
            self._log("AIS", 162e6, -25, f"99900000{i + 1}", {
                "mmsi": f"99900000{i + 1}", "name": name, "callsign": f"DEMO{i + 1}",
                "imo": "", "ship_type": kind, "nav_status": status, "speed_kn": speed,
                "course": round(heading, 1), "heading": round(heading),
                "destination": "DEMO", "draught": 3.0 + i}, lat, lon, floor=-60)

    _PHONES = (
        # kind, dev_sig, name, maker, Apple model, random address, always there
        ("ble", "de0b1e000001", "DEMO iPhone", "Apple", "iPhone", True, True),
        ("ble", "de0b1e000002", "DEMO AirPods", "Apple", "AirPods Pro", True, False),
        ("ble", "de0b1e000003", "DEMO Watch", "Samsung", None, True, False),
        ("ble", "de0b1e000004", "DEMO Band", "Xiaomi", None, False, False),
        ("wifi", "de0f1000001", "DEMO-CASA", "Samsung", None, True, True),
        ("wifi", "de0f1000002", "DEMO-OFICINA", "Xiaomi", None, False, False),
        ("wifi", "de0f1000003", "DEMO-HOTEL", "", None, True, False),
    )
    _APS = (
        ("02:de:00:00:00:01", "DEMO-WIFI", 6, "WPA2-PSK", "TP-Link"),
        ("02:de:00:00:00:02", "DEMO-WIFI", 44, "WPA2-PSK", "TP-Link"),
        ("12:de:00:00:00:03", "DEMO-CAFETERIA", 11, "Open", "Ubiquiti"),
        ("22:de:00:00:00:04", "DEMO-VECINO", 1, "WPA3-SAE", "ASUS"),
    )

    def _phones(self, t):
        for i, (kind, sig, name, maker, apple, rand, always) in enumerate(self._PHONES):
            if not always and self.random.random() < 0.5:
                continue
            mac = f"{'42' if rand else '10'}:de:{i:02x}:00:00:{t // 300 % 250:02x}"
            rssi = -60 - 4 * i + self.random.uniform(-5, 5)
            meta = {"dev_sig": sig, "persona_id": f"P{i + 1:03d}", "manufacturer": maker,
                    "randomized": rand}
            if kind == "ble":
                self._log("BLE-Adv", 2402e6, rssi, mac, dict(
                    meta, name=name, apple_device=apple), floor=-100)
            else:
                self._log("WiFi-Probe", 2437e6, rssi, "CH6", dict(
                    meta, ssid=name, ssids=[name]), floor=-95)
        for i, (bssid, ssid, channel, crypto, maker) in enumerate(self._APS):
            freq = 5000 + 5 * channel if channel > 14 else 2407 + 5 * channel
            self._log("WiFi-AP", freq * 1e6, -48 - 8 * i + self.random.uniform(-3, 3),
                      f"CH{channel}", {"bssid": bssid, "ssid": ssid, "crypto": crypto,
                                       "manufacturer": maker}, device=bssid, floor=-95)

    def _vehicles(self, t):
        cars = ("de00a001", "de00a002", "de00a003", "de00a004", "de00a005")
        self._log("tpms", 433.92e6, -55, None, {
            "sensor_id": cars[t // 20 % len(cars)], "protocol": "Schrader",
            "pressure_kpa": 220 + self.random.randint(-8, 8),
            "temperature_c": 21 + self.random.randint(-3, 3)})
        if self.random.random() < 0.4:
            self._log("keyfob", 433.92e6, -50, None, {
                "data_hex": f"DE0{self.random.randint(1, 6)}KEY", "protocol": "KeeLoq",
                "code_type": "rolling", "bit_count": 66})
        self._log("ISM:Acurite-Tower", 433.92e6, -63, "1234", {
            "model": "Acurite-Tower", "temperature_C": 18.4, "humidity": 61})
        self._log(self.random.choice(("GSM-UPLINK-GSM-900", "LTE-UPLINK-BAND20")),
                  self.random.choice((890.2e6, 847.0e6)), -70, "ARFCN 1", {})

    def _radio(self, t):
        text = self.random.choice(self.words["voice"])
        channel = self.random.randint(1, 8)
        self._log("PMR446", 446e6 + (channel - 0.5) * 12500, -45, f"CH{channel}", {
            "duration_s": 2.0, "transcript": text}, audio="demo.wav")
        if self.random.random() < 0.3:
            self._log("pocsag", 153.35e6, -60, "DEMO", {
                "address": "0000001", "message": self.words["pager"]})
        if self.random.random() < 0.5:
            self._log("lora", 868.1e6, -80, "SF7", {"bandwidth_khz": 125})
        lat, lon = self._at(1200, -800)
        self._log("Meshtastic-Position", 869.525e6, -85, "", {
            "node_id": "!demo0001", "node_name": "DEMO nodo", "altitude_m": 25,
            "sats": 9, "snr": 6.5, "hops": 1}, lat, lon)

    def _drone(self, serial, distance, bearing, altitude, speed, pilot):
        lat, lon = self._polar(distance, bearing)
        rssi = -50 - 20 * math.log10(max(distance, 50) / 50)
        meta = {"drone_id": serial, "ua_type": "Helicopter/Multirotor",
                "geodetic_alt_m": altitude, "speed_ms": speed, "transport": "BLE",
                "operator_id": "DEMO-OP"}
        self._log("RemoteID", 2402e6, rssi, serial, meta, lat, lon, floor=-110)
        lat, lon = self._polar(*pilot)
        self._log("RemoteID-operator", 2402e6, rssi, f"{serial}-op", {
            "drone_id": serial, "operator_id": "DEMO-OP"}, lat, lon, floor=-110)

    # -- helpers --

    def _devices(self):
        """Devices tab and known list."""
        for table in ("personas_wifi", "personas_bt"):
            store = PersonaDB(os.path.join(self.output_dir, "devices.db"), table=table)
            for i, (kind, sig, name, maker, apple, rand, _) in enumerate(self._PHONES):
                if (kind == "ble") == (table == "personas_bt"):
                    store.update_persona(
                        sig, {name}, {f"{'42' if rand else '10'}:de:{i:02x}:00:00:00"},
                        maker, rand, 40 - 5 * i, apple_device=apple)
            store.save()
        aps = ApDB(os.path.join(self.output_dir, "devices.db"))
        now = datetime.now().isoformat()
        for i, (bssid, ssid, channel, crypto, maker) in enumerate(self._APS):
            aps.update_ap(bssid, ssid, channel, crypto, maker, -48 - 8 * i, False,
                          100, 600, now, now, clients=["10:de:05:00:00:00"] if i == 0 else [])
        aps.save()
        for key, name in (("drone:demo-mio-02", "my_drone"), ("ble:de0b1e000001", "my_phone"),
                          ("tpms:de00a001", "my_car"), ("ap:02:de:00:00:00:01", "my_wifi")):
            known.add(self.output_dir, key, self.words[name])

    def _at(self, north, east):
        return (self.lat + north / 111195,
                self.lon + east / (111195 * math.cos(math.radians(self.lat))))

    def _polar(self, distance, bearing):
        b = math.radians(bearing)
        return self._at(distance * math.cos(b), distance * math.sin(b))

    def _log(self, sig, freq, power, channel, meta, lat=None, lon=None, device=None,
             audio=None, floor=-95):
        # What has no position of its own is placed where this receiver is
        d = SignalDetection.create(
            signal_type=sig, frequency_hz=freq, power_db=round(power, 1),
            noise_floor_db=floor, channel=channel,
            latitude=self.lat if lat is None else round(lat, 6),
            longitude=self.lon if lon is None else round(lon, 6),
            device_id=device, audio_file=audio, metadata=json.dumps(meta))
        if self.when is not None:
            d.timestamp = datetime.fromtimestamp(self.when).isoformat()
        self.logger.log(d)


def _write_beeps(path, rate=8000):
    """Two seconds of beeps, to try the play button."""
    samples = [int(9000 * math.sin(2 * math.pi * 880 * n / rate))
               if n // (rate // 4) % 2 == 0 else 0 for n in range(2 * rate)]
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
