"""
Alerts: watches the detections database and raises an alert when a rule fires.

It reads the database instead of hooking into a scanner, so it covers the
server, standalone scanners, mesh agents and the demo alike. Whoever runs a
dashboard runs an engine; several can share a database because each batch of
detections is claimed inside one write transaction.

Alerts are stored as rule + data and turned into text when shown, so the same
alert reads in Spanish or English.
"""

import json
import math
import os
import sqlite3
import threading
import time

from . import db as _db
from . import jsonstore, known
from .entities import entity_of, kind_of

RULES_FILE = "alert_rules.json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    key         TEXT PRIMARY KEY,
    label       TEXT,
    first_seen  REAL NOT NULL,
    last_seen   REAL NOT NULL,
    count       INTEGER NOT NULL,
    zones       TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_epoch    REAL NOT NULL,
    rule        TEXT NOT NULL,
    entity      TEXT,
    label       TEXT,
    latitude    REAL,
    longitude   REAL,
    data        TEXT,
    tak_sent    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_alerts_rule ON alerts(rule, entity, ts_epoch);
CREATE TABLE IF NOT EXISTS alert_cursor (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    last_id     INTEGER NOT NULL
);
"""

# gap_min: minutes of silence after which the same thing alerts again
DEFAULTS = {
    "rules": {
        "drone_new":    {"on": True,  "gap_min": 10},
        "drone_near":   {"on": True,  "gap_min": 10},
        "drone_link":   {"on": False, "gap_min": 10},
        "returning":    {"on": False, "gap_min": 20},
        "interference": {"on": False, "gap_min": 10},
        "emergency":    {"on": False, "gap_min": 10},
    },
    # A zone with no lat/lon is centred on this sensor
    "zones": [{"name": "", "lat": None, "lon": None, "radius_m": 2000}],
    "tak": True,
    "lang": "es",
}

_INTERFERENCE = ("jamming", "jamming-inferred", "WiFi-Deauth", "WiFi-EvilTwin")
_RETURNING_KINDS = ("ble", "wifi", "tpms", "keyfob")
_EMERGENCY_SQUAWKS = ("7500", "7600", "7700")

MAX_AGE_S = 600      # older detections (imports, late mesh rows) don't alert
TAK_RETRY_S = 300    # an alert TAK couldn't take is retried for this long
BATCH = 2000


# --- settings --------------------------------------------------------------

def default_lang():
    """Language of the alerts sent to TAK until the user picks one."""
    return "en" if os.environ.get("SDRTAK_LANG", "").lower().startswith("en") else "es"


def load_rules(output_dir):
    return clean_rules(jsonstore.read(os.path.join(output_dir, RULES_FILE),
                                      {"lang": default_lang()}))


def save_rules(output_dir, data):
    return jsonstore.update(os.path.join(output_dir, RULES_FILE),
                            lambda _: clean_rules(data), {})


def _number(value, low, high, fallback):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return fallback
    return min(max(value, low), high) if math.isfinite(value) else fallback


def clean_rules(data):
    """Settings with every field present and in range, whatever came in."""
    stored = data.get("rules") if isinstance(data.get("rules"), dict) else {}
    rules = {}
    for name, default in DEFAULTS["rules"].items():
        got = stored.get(name) if isinstance(stored.get(name), dict) else {}
        rules[name] = {"on": bool(got.get("on", default["on"])),
                       "gap_min": _number(got.get("gap_min"), 1, 1440, default["gap_min"])}
    zones = data.get("zones")
    if not isinstance(zones, list):
        zones = DEFAULTS["zones"]
    clean = []
    for z in zones[:20]:
        if not isinstance(z, dict):
            continue
        lat = _number(z.get("lat"), -90, 90, None)
        lon = _number(z.get("lon"), -180, 180, None)
        if lat is None or lon is None:
            lat = lon = None
        clean.append({"name": " ".join(str(z.get("name") or "").split())[:40],
                      "lat": lat, "lon": lon,
                      "radius_m": round(_number(z.get("radius_m"), 10, 100000, 2000))})
    return {"rules": rules, "zones": clean, "tak": bool(data.get("tak", True)),
            "lang": "en" if data.get("lang") == "en" else "es"}


def home_position(output_dir):
    """Where this sensor is: dragged on the map, set in the config, or GPS."""
    def coords(d, lat="lat", lon="lon"):
        try:
            return float(d[lat]), float(d[lon])
        except (KeyError, TypeError, ValueError):
            return None

    def file(name):
        return jsonstore.read(os.path.join(output_dir, name), {})

    pos = coords(file("position_overrides.json").get("server"))
    if pos is None:
        pos = coords(file("server_info.json").get("server_position"))
        if pos == (0.0, 0.0):    # the example config's placeholder
            pos = None
    return pos or coords(file("gps.json"))


def distance_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2)
         * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 12742000 * math.asin(math.sqrt(min(1.0, a)))


# --- text ------------------------------------------------------------------

_TEXT = {
    "es": {
        "drone_new": "Dron desconocido: {label}",
        "drone_near": "Dron desconocido {label} a {distance} de {zone}",
        "drone_link": "Posible enlace de dron: {label}",
        "returning": "Ha vuelto un dispositivo: {label} (sin verse {away})",
        "jamming": "Posible interferencia en {label}",
        "jamming-inferred": "Posible interferencia en {label}",
        "WiFi-Deauth": "Ataque de desconexión WiFi desde {label}",
        "WiFi-EvilTwin": "Posible red WiFi suplantada: {label}",
        "emergency": "Aeronave en emergencia: {label}, {reason}",
        "home": "tu posición",
        "7500": "7500 secuestro", "7600": "7600 fallo de radio",
        "7700": "7700 emergencia general",
    },
    "en": {
        "drone_new": "Unknown drone: {label}",
        "drone_near": "Unknown drone {label}, {distance} from {zone}",
        "drone_link": "Possible drone link: {label}",
        "returning": "A device is back: {label} (away for {away})",
        "jamming": "Possible interference on {label}",
        "jamming-inferred": "Possible interference on {label}",
        "WiFi-Deauth": "WiFi disconnection attack from {label}",
        "WiFi-EvilTwin": "Possible fake WiFi network: {label}",
        "emergency": "Aircraft in emergency: {label}, {reason}",
        "home": "your position",
        "7500": "7500 hijacking", "7600": "7600 radio failure",
        "7700": "7700 general emergency",
    },
}


def text_of(alert, lang):
    """One line describing an alert row (as returned by list_alerts)."""
    words = _TEXT["en" if lang == "en" else "es"]
    data = alert["data"]
    metres = data.get("distance_m")
    distance = ""
    if metres is not None:
        distance = f"{metres} m"
        if metres >= 1000:
            distance = f"{metres / 1000:.1f} km"
            if words is _TEXT["es"]:
                distance = distance.replace(".", ",")
    minutes = round(data.get("away_min") or 0)
    squawk = data.get("squawk") or ""
    rule = data.get("signal_type") if alert["rule"] == "interference" else alert["rule"]
    return words.get(rule, rule).format(
        label=alert["label"], distance=distance,
        zone=data.get("zone") or words["home"],
        away=f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min",
        reason=words.get(squawk) or data.get("emergency") or squawk)


# --- engine ----------------------------------------------------------------

class AlertEngine:
    """Evaluates new detections every couple of seconds in a thread."""

    INTERVAL_S = 2.0

    def __init__(self, output_dir, tak_client=None):
        self.output_dir = str(output_dir)
        self.tak_client = tak_client
        self._conn = None
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="alerts")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        warned = False
        while not self._stop.is_set():
            try:
                if not self.step():
                    self._stop.wait(self.INTERVAL_S)
            except (sqlite3.Error, OSError) as e:
                # Typically a database owned by root while `web` runs as a
                # normal user: everything else in the dashboard still works.
                if not warned:
                    print(f"[ALERTS] Not available: {e}")
                    warned = True
                self._close()
                self._stop.wait(30)
        self._close()

    def _close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def step(self):
        """Process one batch. True if there may be more waiting."""
        if self._conn is None:
            path = _db.default_db_path(self.output_dir)
            if not os.path.exists(path):
                return False
            self._conn = _db.connect(path)
            self._conn.executescript(SCHEMA)
        rules = load_rules(self.output_dir)
        more = self._process(rules)
        if self.tak_client and rules["tak"]:
            self._send_to_tak(rules["lang"])
        return more

    def _process(self, rules):
        conn = self._conn
        row = conn.execute("SELECT last_id FROM alert_cursor").fetchone()
        if row and row[0] >= _db.max_rowid(conn):
            return False
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Read again: another engine may have taken the batch meanwhile
            row = conn.execute("SELECT last_id FROM alert_cursor").fetchone()
            last = row[0] if row else 0
            rows = conn.execute(
                "SELECT id, ts_epoch, signal_type, frequency_hz, channel, latitude, "
                "longitude, device_id, metadata FROM detections "
                "WHERE id > ? ORDER BY id LIMIT ?", (last, BATCH)).fetchall()
            if rows:
                batch = _Batch(conn, rules, known.load(self.output_dir),
                               home_position(self.output_dir))
                for r in rows:
                    batch.add(r)
                batch.save()
                conn.execute("INSERT OR REPLACE INTO alert_cursor VALUES (1, ?)",
                             (rows[-1]["id"],))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return len(rows) == BATCH

    def _send_to_tak(self, lang):
        for alert in list_alerts(self._conn, since_epoch=time.time() - TAK_RETRY_S,
                                 unsent=True):
            text = text_of(alert, lang)
            if not self.tak_client.send_alert(
                    alert["id"], text, alert["latitude"], alert["longitude"]):
                return    # not connected: try again on the next round
            self._conn.execute("UPDATE alerts SET tak_sent = 1 WHERE id = ?",
                               (alert["id"],))


class _Batch:
    """State of one transaction: entities touched so far and the rules."""

    def __init__(self, conn, settings, known_devices, home):
        self.conn = conn
        self.rules = settings["rules"]
        self.zones = settings["zones"]
        self.known = known_devices
        self.home = home
        self.now = time.time()
        self.entities = {}

    def add(self, r):
        try:
            meta = json.loads(r["metadata"]) if r["metadata"] else {}
        except ValueError:
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        sig, ts = r["signal_type"], r["ts_epoch"]
        fresh = abs(self.now - ts) <= MAX_AGE_S
        if sig in _INTERFERENCE and fresh:
            label = str(meta.get("ssid") or meta.get("src") or r["channel"] or sig)
            self.alert("interference", f"{sig}:{label}", label, r, {"signal_type": sig},
                       once=True)

        key, label = entity_of(sig, r["channel"], r["device_id"], meta,
                               (r["frequency_hz"] or 0) / 1e6)
        if not key:
            return
        e = self.entities.get(key) or self._load(key)
        away = None if e is None else ts - e["last_seen"]
        if e is None:
            e = {"label": label, "first_seen": ts, "last_seen": ts, "count": 0, "zones": {}}
        self.entities[key] = e
        e["first_seen"] = min(e["first_seen"], ts)
        e["last_seen"] = max(e["last_seen"], ts)
        e["count"] += 1
        # An aircraft is first heard by its address and only later by callsign
        if label and label.lower() != key.split(":", 1)[1]:
            e["label"] = label
        if fresh:
            self._check(key, e, away, sig, r, meta)

    def _check(self, key, e, away, sig, r, meta):
        kind = kind_of(key)
        if kind == "aircraft":
            squawk = str(meta.get("squawk") or "")
            emergency = (meta.get("emergency") or "").strip()
            if squawk in _EMERGENCY_SQUAWKS or emergency.lower() not in ("", "none"):
                self.alert("emergency", key, e["label"], r,
                           {"squawk": squawk, "emergency": emergency}, once=True)
            return
        if key in self.known:
            return

        def back(rule):
            return away is None or away >= self.rules[rule]["gap_min"] * 60

        if sig == "RemoteID":
            if not self._check_zones(key, e, r) and back("drone_new"):
                self.alert("drone_new", key, e["label"], r, {})
        elif kind == "drone" and sig != "RemoteID-operator":
            if back("drone_link"):
                self.alert("drone_link", key, e["label"], r, {}, position=False)
        elif kind in _RETURNING_KINDS and away is not None and back("returning"):
            self.alert("returning", key, e["label"], r, {"away_min": away / 60},
                       position=False)

    def _check_zones(self, key, e, r):
        """Alert if the drone has just entered a zone. True if it did."""
        if r["latitude"] is None or r["longitude"] is None:
            return False
        hit = None
        for z in self.zones:
            lat, lon = (z["lat"], z["lon"]) if z["lat"] is not None else (self.home or (None, None))
            if lat is None:
                continue
            distance = distance_m(lat, lon, r["latitude"], r["longitude"])
            if distance > z["radius_m"]:
                continue
            zone_id = f"{z['name']}|{z['lat']}|{z['lon']}"
            last_inside = e["zones"].get(zone_id)
            e["zones"][zone_id] = r["ts_epoch"]
            gap = self.rules["drone_near"]["gap_min"] * 60
            if last_inside is None or r["ts_epoch"] - last_inside >= gap:
                if hit is None or distance < hit[0]:
                    hit = (distance, z["name"])
        if hit is None or not self.rules["drone_near"]["on"]:
            return False
        self.alert("drone_near", key, e["label"], r,
                   {"distance_m": round(hit[0]), "zone": hit[1]})
        return True

    def alert(self, rule, entity, label, r, data, once=False, position=True):
        """Store an alert. `once`: not if the same one fired within the gap."""
        settings = self.rules[rule]
        if not settings["on"]:
            return
        if once and self.conn.execute(
                "SELECT 1 FROM alerts WHERE rule = ? AND entity = ? AND ts_epoch > ?",
                (rule, entity, r["ts_epoch"] - settings["gap_min"] * 60)).fetchone():
            return
        self.conn.execute(
            "INSERT INTO alerts (ts_epoch, rule, entity, label, latitude, longitude, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (r["ts_epoch"], rule, entity, label,
             r["latitude"] if position else None,
             r["longitude"] if position else None, json.dumps(data)))

    def _load(self, key):
        row = self.conn.execute(
            "SELECT label, first_seen, last_seen, count, zones FROM entities "
            "WHERE key = ?", (key,)).fetchone()
        return dict(row, zones=json.loads(row["zones"] or "{}")) if row else None

    def save(self):
        self.conn.executemany(
            "INSERT OR REPLACE INTO entities VALUES (?, ?, ?, ?, ?, ?)",
            [(k, e["label"], e["first_seen"], e["last_seen"], e["count"],
              json.dumps(e["zones"]) if e["zones"] else None)
             for k, e in self.entities.items()])


# --- reading ---------------------------------------------------------------

def list_alerts(conn, since_id=0, since_epoch=None, until_epoch=None, limit=200,
                unsent=False):
    """Newest first. [] if the database has no alerts table yet."""
    where, params = ["id > ?"], [since_id]
    if since_epoch is not None:
        where.append("ts_epoch >= ?")
        params.append(since_epoch)
    if until_epoch is not None:
        where.append("ts_epoch <= ?")
        params.append(until_epoch)
    if unsent:
        where.append("tak_sent = 0")
    try:
        rows = conn.execute(
            f"SELECT * FROM alerts WHERE {' AND '.join(where)} "
            f"ORDER BY id DESC LIMIT ?", params + [limit]).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(r, data=json.loads(r["data"] or "{}")) for r in rows]


def first_seen(conn, keys):
    """{key: epoch of the very first time it was seen}"""
    out = {}
    keys = list(keys)
    for i in range(0, len(keys), 500):
        part = keys[i:i + 500]
        try:
            out.update((r[0], r[1]) for r in conn.execute(
                f"SELECT key, first_seen FROM entities WHERE key IN "
                f"({','.join('?' * len(part))})", part))
        except sqlite3.OperationalError:
            return {}
    return out


def clear_alerts(output_dir):
    conn = _db.connect(_db.default_db_path(output_dir))
    try:
        conn.executescript(SCHEMA)
        conn.execute("DELETE FROM alerts")
    finally:
        conn.close()
