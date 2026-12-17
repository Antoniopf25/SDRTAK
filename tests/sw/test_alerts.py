"""
Tests for the alert engine and the known-devices list.

Run:
    python3 tests/sw/test_alerts.py
"""

import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from utils import alerts, db, jsonstore, known  # noqa: E402
from utils.logger import SignalDetection  # noqa: E402

HOME = (40.0, -3.0)


class Site:
    """An output directory with a database, plus an engine on it."""

    def __init__(self, folder, home=HOME, tak=None, **rules):
        self.dir = folder
        self.conn = db.connect(db.default_db_path(folder))
        if home:
            jsonstore.update(os.path.join(folder, "gps.json"),
                             lambda _: {"lat": home[0], "lon": home[1]}, {})
        alerts.save_rules(folder, {"rules": {k: {"on": v} for k, v in rules.items()}})
        self.engine = alerts.AlertEngine(folder, tak)

    def hear(self, sig, channel="", meta=None, lat=None, lon=None, ago=0):
        d = SignalDetection.create(
            signal_type=sig, frequency_hz=433e6, power_db=-40, noise_floor_db=-90,
            channel=channel, latitude=lat, longitude=lon,
            metadata=json.dumps(meta or {}))
        d.timestamp = datetime.fromtimestamp(time.time() - ago).isoformat()
        db.insert_detection(self.conn, d)

    def drone(self, name="D1", north_m=5000, ago=0):
        self.hear("RemoteID", name, {"drone_id": name},
                  HOME[0] + north_m / 111195, HOME[1], ago)

    def new(self):
        """Alerts raised since the last call, oldest first, as (rule, text)."""
        seen = getattr(self, "_seen", 0)
        while self.engine.step():
            pass
        got = alerts.list_alerts(self.conn, since_id=seen)[::-1]
        if got:
            self._seen = got[-1]["id"]
        return [(a["rule"], alerts.text_of(a, "es")) for a in got]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.engine._close()
        self.conn.close()


def site(test):
    def run():
        with tempfile.TemporaryDirectory() as folder:
            test(folder)
        print(f"  [PASS] {test.__doc__.splitlines()[0]}")
    return run


@site
def test_new_drone(folder):
    """an unknown drone alerts once, and again when it returns"""
    with Site(folder) as s:
        s.drone(ago=1200)        # too old to alert, but remembered
        assert s.new() == []
        s.drone(ago=300)
        assert s.new() == [("drone_new", "Dron desconocido: D1")]
        for ago in (200, 100, 5):
            s.drone(ago=ago)
        assert s.new() == []


@site
def test_drone_enters_zone(folder):
    """a drone entering the zone alerts once per visit"""
    with Site(folder) as s:
        s.drone(north_m=3000, ago=60)
        assert [r for r, _ in s.new()] == ["drone_new"]
        s.drone(north_m=1500, ago=50)
        assert s.new() == [("drone_near", "Dron desconocido D1 a 1,5 km de tu posición")]
        # Hovering around the edge is still the same visit
        for north in (2100, 1900, 2100, 800):
            s.drone(north_m=north, ago=20)
        assert s.new() == []
        # First heard already inside: one alert, not two
        s.drone("D2", north_m=500)
        assert [r for r, _ in s.new()] == ["drone_near"]


@site
def test_zones(folder):
    """named zones elsewhere; no position means no distance alert"""
    with Site(folder, home=None) as s:
        s.drone("A", north_m=10)
        assert [r for r, _ in s.new()] == ["drone_new"]
        rules = alerts.load_rules(folder)
        rules["zones"] = [{"name": "Finca", "lat": HOME[0], "lon": HOME[1], "radius_m": 300}]
        alerts.save_rules(folder, rules)
        s.drone("B", north_m=100)
        assert s.new() == [("drone_near", "Dron desconocido B a 100 m de Finca")]


@site
def test_known_devices(folder):
    """known devices raise nothing"""
    with Site(folder, returning=True) as s:
        known.add(folder, "drone:d1", "  Mi   dron ")
        assert known.load(folder)["drone:d1"]["name"] == "Mi dron"
        s.drone("D1", north_m=100)
        assert s.new() == []
        known.remove(folder, "drone:d1")
        assert known.load(folder) == {}
        for bad in (None, "", "nokind", "x:" + "y" * 300):
            try:
                known.add(folder, bad, "x")
            except ValueError:
                continue
            raise AssertionError(f"accepted {bad!r}")


@site
def test_optional_rules(folder):
    """the other rules are off until switched on"""
    def everything(s):
        s.hear("BLE-Adv", "aa", {"dev_sig": "f00d", "apple_device": "AirPods"}, ago=1800)
        s.hear("BLE-Adv", "bb", {"dev_sig": "f00d", "apple_device": "AirPods"}, ago=5)
        s.hear("jamming", "GPS L1", {}, ago=5)
        s.hear("jamming", "GPS L1", {}, ago=4)
        s.hear("WiFi-EvilTwin", "CH6", {"ssid": "CASA"}, ago=4)
        s.hear("DroneCtrl", "", {"protocol": "ELRS"}, ago=4)
        s.hear("ADS-B", "3c6444", {"icao": "3c6444", "callsign": "DLH1 ", "squawk": "7700"}, ago=4)
        s.hear("ADS-B", "3c6444", {"icao": "3c6444", "callsign": "DLH1 ", "squawk": "7700"}, ago=3)
        s.hear("ADS-B", "aaaaaa", {"icao": "aaaaaa", "emergency": "none", "squawk": "1200"}, ago=3)
        return s.new()

    with Site(folder) as s:
        assert everything(s) == []
    with tempfile.TemporaryDirectory() as other:
        with Site(other, returning=True, interference=True, emergency=True,
                  drone_link=True) as s:
            assert everything(s) == [
                ("returning", "Ha vuelto un dispositivo: AirPods (sin verse 30 min)"),
                ("interference", "Posible interferencia en GPS L1"),
                ("interference", "Posible red WiFi suplantada: CASA"),
                ("drone_link", "Posible enlace de dron: ELRS"),
                ("emergency", "Aeronave en emergencia: DLH1, 7700 emergencia general")]


@site
def test_bad_settings(folder):
    """nonsense in the settings file falls back to safe values"""
    r = alerts.clean_rules({"rules": {"drone_new": {"on": 0, "gap_min": "x"}, "returning": 3},
                            "zones": [{"radius_m": 1e12, "lat": 95, "lon": None}, "z",
                                      {"lat": float("nan"), "lon": 3, "radius_m": None}],
                            "lang": "fr"})
    assert r["rules"]["drone_new"] == {"on": False, "gap_min": 10}
    assert r["rules"]["drone_near"]["on"] is True
    assert [z["radius_m"] for z in r["zones"]] == [100000, 2000]
    assert r["zones"][0]["lat"] is r["zones"][1]["lat"] is None
    assert r["lang"] == "es"
    with open(os.path.join(folder, alerts.RULES_FILE), "w") as f:
        f.write("{broken")
    assert alerts.load_rules(folder)["rules"]["drone_new"]["on"] is True


@site
def test_two_engines(folder):
    """two engines on one database don't alert twice"""
    with Site(folder) as s:
        other = alerts.AlertEngine(folder)
        for i in range(300):
            s.drone(f"D{i}")
        threads = [threading.Thread(target=e.step) for e in (s.engine, other)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(alerts.list_alerts(s.conn, limit=1000)) == 300
        assert alerts.first_seen(s.conn, ["drone:d7", "drone:nope"]).keys() == {"drone:d7"}
        other._close()


@site
def test_tak(folder):
    """alerts go to TAK once, waiting while it is disconnected"""
    class Tak:
        up = False
        sent = []

        def send_alert(self, alert_id, text, lat, lon):
            if self.up:
                self.sent.append((text, lat is not None))
            return self.up

    tak = Tak()
    with Site(folder, tak=tak) as s:
        s.drone()
        s.engine.step()
        assert tak.sent == []
        tak.up = True
        s.engine.step()
        s.engine.step()
        assert tak.sent == [("Dron desconocido: D1", True)]
        rules = alerts.load_rules(folder)
        alerts.save_rules(folder, dict(rules, tak=False))
        s.drone("D2")
        s.engine.step()
        assert len(tak.sent) == 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("All alert tests passed")
