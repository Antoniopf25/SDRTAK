"""
Tests for the demo, the replay of a recording, the exports and the web API
behind the known list and the alerts. Everything runs on this machine.

Run:
    python3 tests/sw/test_export_demo.py
"""

import csv
import io
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from scanners import demo  # noqa: E402
from utils import db, known  # noqa: E402
from utils.logger import SignalDetection, SignalLogger  # noqa: E402
from web import export  # noqa: E402
from web.server import start_web_server_background  # noqa: E402

KML = "{http://www.opengis.net/kml/2.2}"


def logger_for(folder):
    out = SignalLogger(folder, signal_type="demo", device_id="demo", min_snr_db=0,
                       session_kind="demo")
    out.start()
    return out


def recorded_scene(folder):
    """An hour of the invented scene, plus a device with a hostile name."""
    demo._prepare(folder, "es")
    demo._write_info(folder, (39.4441, -0.3160), "test")
    log = logger_for(folder)
    demo.Scene(log, folder, (39.4441, -0.3160), "es").history(step=60)
    log.log(SignalDetection.create(
        signal_type="AIS", frequency_hz=162e6, power_db=-30, noise_floor_db=-60,
        channel="999000099", latitude=39.45, longitude=-0.31,
        metadata=json.dumps({"mmsi": "999000099", "name": '=HYPERLINK("http://x")'})))
    log.stop()


def count(folder):
    conn = db.connect(db.default_db_path(folder), readonly=True)
    try:
        return conn.execute("SELECT COUNT(*) FROM detections").fetchone()[0]
    finally:
        conn.close()


def test_exports(folder):
    text = export.build(folder, "csv", "es").decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert rows[0][0] == "Fecha" and len(rows) == count(folder) + 1
    ship = next(r for r in rows if "HYPERLINK" in r[3])
    assert ship[3].startswith("'="), "a spreadsheet would run this: " + ship[3]
    assert "," in ship[6] and "." not in ship[6], ship[6]
    english = list(csv.reader(io.StringIO(
        export.build(folder, "csv", "en", ["vessels"]).decode("utf-8-sig"))))
    assert english[0][0] == "Date" and {r[1] for r in english[1:]} == {"Vessels"}

    names = [e.text for e in ET.fromstring(export.build(folder, "kml")).iter(KML + "name")]
    assert '=HYPERLINK("http://x")' in names, names

    for lang in ("es", "en"):
        assert export.build(folder, "pdf", lang).startswith(b"%PDF")

    everything = export.build(folder, "csv", "en")
    key = "vessel:999000099"
    known.add(folder, key, "Mine")
    assert b"Mine" in export.build(folder, "csv", "en")
    hidden = export.build(folder, "csv", "en", hide_known=True)
    assert b"HYPERLINK" not in hidden and len(hidden) < len(everything)
    known.remove(folder, key)

    with tempfile.TemporaryDirectory() as empty:
        for fmt in export.FORMATS:
            assert export.build(empty, fmt), "nothing recorded must not fail"
    print("  [PASS] CSV, KML and PDF, in both languages, also with no data")


def test_replay(folder):
    with tempfile.TemporaryDirectory() as out:
        demo._prepare(out, "es")
        log = logger_for(out)
        n = sum(1 for _ in demo.replay(log, out, db.default_db_path(folder), speed=1e9))
        log.stop()
        assert n == count(out) == count(folder)
    print("  [PASS] a recording is replayed whole and left as it was")


def test_api(folder):
    thread = start_web_server_background(folder, 0)
    server = thread.server
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, method="GET", body=None):
        req = urllib.request.Request(base + path, method=method, data=(
            None if body is None else json.dumps(body).encode()),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if "json" in r.headers["Content-Type"] else raw

    def refused(path, *args):
        try:
            call(path, *args)
        except urllib.error.HTTPError as e:
            return e.code
        raise AssertionError(f"{path} should have been refused")

    try:
        for name in ("i18n.js", "alerts.js", "app.js", "style.css"):
            assert call("/static/" + name)
        ships = call("/api/cat/vessels")["rows"]
        key = ships[0]["entity"]
        call("/api/known", "POST", {"key": key, "name": "  Mi   barco "})
        assert call("/api/known")["known"][key]["name"] == "Mi barco"
        assert len(call("/api/cat/vessels?known=0")["rows"]) == len(ships) - 1
        marked = [r for r in call("/api/cat/vessels")["rows"] if r.get("known")]
        assert [r["known"] for r in marked] == ["Mi barco"]
        call("/api/known?key=" + key, "DELETE")
        assert key not in call("/api/known")["known"]
        assert refused("/api/known", "POST", {"key": 5, "name": "x"}) == 400

        rules = call("/api/alerts/rules")["settings"]
        assert rules["rules"]["drone_new"]["on"] and not rules["rules"]["returning"]["on"]
        rules["zones"].append({"name": "Casa", "lat": "39.5", "lon": "-0.3",
                               "radius_m": "500"})
        saved = call("/api/alerts/rules", "POST", rules)["settings"]
        assert saved["zones"][1] == {"name": "Casa", "lat": 39.5, "lon": -0.3,
                                     "radius_m": 500}
        assert call("/api/alerts?lang=en&since=0")["alerts"] is not None
        assert refused("/api/alerts?since=x") == 400

        assert call("/api/export?format=csv&cat=vessels&lang=es").startswith(b"\xef\xbb\xbf")
        assert refused("/api/export?format=exe") == 400
    finally:
        server.shutdown()
        server.server_close()
        server.tailer.stop()
        server.alert_engine.stop()
    print("  [PASS] API: known list, rules, alerts, export")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        recorded_scene(d)
        test_exports(d)
        test_replay(d)
        test_api(d)
    print("All demo and export tests passed")
