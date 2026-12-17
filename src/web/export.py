"""
Exports: the stored detections as CSV, KML or a PDF report.

  CSV  every detection, one per line. In Spanish it uses ";" and decimal
       commas, which is what Excel expects there.
  KML  Google Earth, ATAK and WinTAK: last position and track of everything
       that reports its own, plus the alerts and the alert zones.
  PDF  a printable report: totals, activity, map, alerts and lists
       (drawn in report.py).
"""

import csv
import io
import json
import math
import os
import re
import time
from datetime import datetime
from xml.sax.saxutils import escape

from utils import alerts, known
from utils.entities import SELF_LOCATED, entity_of, kind_of
from utils.tak import _XML_ILLEGAL

from .categories import CATEGORY_LABELS
from .fetch import _load_transcripts, _open_ro, _row_to_detection_dict

FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "kml": "application/vnd.google-earth.kml+xml; charset=utf-8",
    "pdf": "application/pdf",
}

MAX_TRACK_POINTS = 2000

_ES = {
    "Date": "Fecha", "Category": "Categoría", "Type": "Tipo", "Device": "Dispositivo",
    "Known as": "Conocido como", "Channel": "Canal", "Frequency (MHz)": "Frecuencia (MHz)",
    "Power (dB)": "Potencia (dB)", "Latitude": "Latitud", "Longitude": "Longitud",
    "Position of": "Posición de", "emitter": "emisor", "receiver": "receptor",
    "Detail": "Detalle", "Transcript": "Transcripción", "Node": "Nodo",
    "Session": "Sesión", "Data": "Datos", "server": "servidor",
    "Voice": "Voz", "Aircraft": "Aeronaves", "Vessels": "Barcos", "Keyfobs": "Mandos",
    "TPMS": "Sensores de neumáticos", "Cellular": "Telefonía",
    "Devices": "WiFi y Bluetooth", "Pagers": "Buscapersonas",
    "Jamming": "Interferencias", "Rogue": "Ataques WiFi", "Other": "Otros",
    "Alert": "Aviso", "Alerts": "Avisos", "Alert zones": "Zonas de aviso",
    "Operators": "Operadores", "Operator of": "Operador de", "Track": "Recorrido",
    "Last seen": "Última vez", "First seen": "Primera vez", "Altitude": "Altitud",
    "Speed": "Velocidad", "Radio activity report": "Informe de actividad radioeléctrica",
    "DEMO: invented or recorded data": "DEMO: datos inventados o grabados", "Generated": "Generado",
    "Period": "Periodo", "Sensor position": "Posición del sensor",
    "unknown": "desconocida", "Detections": "Detecciones",
    "Different devices": "Dispositivos distintos", "Summary": "Resumen",
    "Activity": "Actividad", "Map": "Mapa",
    "detections per interval": "detecciones por intervalo",
    "No detections in this period": "Sin detecciones en este periodo",
    "No alerts in this period": "Sin avisos en este periodo",
    "east of the centre (km)": "al este del centro (km)",
    "north of the centre (km)": "al norte del centro (km)",
    "Only what reports its own position is drawn.":
        "Solo se dibuja lo que transmite su propia posición.",
    "Name": "Nombre", "Time": "Hora", "Messages": "Mensajes", "Callsign": "Indicativo",
    "Position": "Posición", "Destination": "Destino", "Protocol": "Protocolo",
    "Count": "Veces", "Vendor": "Fabricante", "Network": "Red", "Security": "Seguridad",
    "WiFi networks": "Redes WiFi", "WiFi clients": "Clientes WiFi",
    "Bluetooth devices": "Dispositivos Bluetooth", "Subject": "Origen", "Band": "Banda",
    "page": "página", "{n} more, see the CSV export": "{n} más, en la exportación CSV",
}


def _panel_spanish():
    """The dashboard's dictionary: ship types, statuses and so on."""
    path = os.path.join(os.path.dirname(__file__), "static", "i18n.js")
    with open(path, encoding="utf-8") as f:
        return json.loads(re.search(r"const _ES = (\{.*?\n\});", f.read(), re.S).group(1))


def filename(fmt):
    return f"sdrtak-{datetime.now():%Y%m%d-%H%M}.{fmt}"


def build(output_dir, fmt, lang="es", categories=(), session_id=None,
          window_seconds=None, hide_known=False):
    """The exported file as bytes."""
    data = Selection(str(output_dir), lang, categories, session_id,
                     window_seconds, hide_known)
    if fmt == "pdf":
        from .report import render    # matplotlib takes a second to load
        return render(data)
    return {"csv": _csv, "kml": _kml}[fmt](data)


class Selection:
    """The chosen detections, and what the three formats need to know."""

    def __init__(self, output_dir, lang="es", categories=(), session_id=None,
                 window_seconds=None, hide_known=False):
        self.output_dir = output_dir
        self.lang = lang
        self._words = None
        self.categories = set(categories)
        self.hide_known = hide_known
        self.known = known.load(output_dir)
        self.home = alerts.home_position(output_dir)
        self.settings = alerts.load_rules(output_dir)
        self.session_id = session_id
        self.since = time.time() - window_seconds if window_seconds else None
        self.transcripts = _load_transcripts(output_dir)
        self.alerts = []
        self.demo = False
        self.period = None
        conn = _open_ro(output_dir)
        if conn is None:
            return
        try:
            where, params = self._where()
            first, last = conn.execute(
                f"SELECT MIN(ts_epoch), MAX(ts_epoch) FROM detections {where}",
                params).fetchone()
            if first:
                self.period = (first, last)
                if not self.categories:
                    self.alerts = alerts.list_alerts(
                        conn, since_epoch=first - 1, until_epoch=last + 1, limit=5000)
            self.demo = conn.execute(
                "SELECT 1 FROM sessions WHERE kind = 'demo' LIMIT 1").fetchone() is not None
        finally:
            conn.close()

    def t(self, text):
        if self.lang == "en":
            return text
        if self._words is None:
            self._words = {**_panel_spanish(), **_ES}
        return self._words.get(text, text)

    def label_of(self, category):
        return self.t(CATEGORY_LABELS.get(category, "Other"))

    def _where(self):
        clauses, params = [], []
        if self.session_id is not None:
            clauses.append("session_id = ?")
            params.append(self.session_id)
        if self.since is not None:
            clauses.append("ts_epoch >= ?")
            params.append(self.since)
        return ("WHERE " + " AND ".join(clauses) if clauses else ""), params

    def detections(self):
        """Selected detections, oldest first, with entity and known name."""
        conn = _open_ro(self.output_dir)
        if conn is None:
            return
        try:
            where, params = self._where()
            for r in conn.execute(
                    f"SELECT * FROM detections {where} ORDER BY ts_epoch, id", params):
                d = _row_to_detection_dict(r, self.transcripts)
                if self.categories and d["category"] not in self.categories:
                    continue
                key, label = entity_of(d["signal_type"], d["channel"], r["device_id"],
                                       d["meta"], d["frequency_mhz"])
                name = self.known.get(key, {}).get("name", "")
                if name and self.hide_known:
                    continue
                d.update(entity=key, entity_label=label, known=name,
                         ts_epoch=r["ts_epoch"], session=r["session_id"],
                         node=r["agent_id"])
                yield d
        finally:
            conn.close()

    def tracks(self):
        """{(category, entity, is_operator): {"name", "last", "points"}} of
        everything that reports its own position. Points are (time, lat, lon)."""
        tracks = {}
        for d in self.detections():
            lat, lon = d["latitude"], d["longitude"]
            if not lat and not lon:    # none, or the 0,0 of a decoder with no fix
                continue
            if kind_of(d["entity"]) not in SELF_LOCATED or d["signal_type"] in (
                    "DroneCtrl", "DroneVideo", "FPV-Analog"):
                continue
            key = (d["category"], d["entity"], d["signal_type"] == "RemoteID-operator")
            track = tracks.setdefault(key, {"points": [], "name": d["known"] or d["entity_label"]})
            track["last"] = d
            # Aircraft and ships are named some messages after their position
            if not d["known"] and d["entity_label"].lower() != d["entity"].split(":", 1)[1]:
                track["name"] = d["entity_label"]
            if not track["points"] or track["points"][-1][1:] != (lat, lon):
                track["points"].append((d["ts_epoch"], lat, lon))
        for track in tracks.values():
            step = len(track["points"]) // MAX_TRACK_POINTS + 1
            if step > 1:
                track["points"] = track["points"][::step] + track["points"][-1:]
        return tracks

    def zones(self):
        """(name, lat, lon, radius) of the alert zones that have a place."""
        for z in self.settings["zones"]:
            place = (z["lat"], z["lon"]) if z["lat"] is not None else self.home
            if place:
                yield (z["name"], *place, z["radius_m"])


def circle(lat, lon, radius_m, steps=48):
    """Points (lat, lon) around a place."""
    for i in range(steps + 1):
        a = 2 * math.pi * i / steps
        yield (lat + radius_m * math.cos(a) / 111195,
               lon + radius_m * math.sin(a)
               / (111195 * max(0.01, math.cos(math.radians(lat)))))


# --- CSV -------------------------------------------------------------------

def _cell(value):
    """A spreadsheet runs text that starts with = + - @ as a formula, and this
    text comes from whoever was transmitting."""
    value = " ".join(str(value or "").split())
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def _csv(data):
    spanish = data.lang != "en"

    def number(value, digits):
        if value is None:
            return ""
        text = f"{value:.{digits}f}"
        return text.replace(".", ",") if spanish else text

    out = io.StringIO()
    writer = csv.writer(out, delimiter=";" if spanish else ",")
    writer.writerow([data.t(h) for h in (
        "Date", "Category", "Type", "Device", "Known as", "Channel", "Frequency (MHz)",
        "Power (dB)", "SNR (dB)", "Latitude", "Longitude", "Position of", "Detail",
        "Transcript", "Node", "Session", "Data")])
    for d in data.detections():
        own = kind_of(d["entity"]) in SELF_LOCATED
        writer.writerow([
            d["timestamp"].replace("T", " ")[:19], data.label_of(d["category"]),
            _cell(d["signal_type"]), _cell(d["entity_label"]), _cell(d["known"]),
            _cell(d["channel"]), number(d["frequency_mhz"], 4), number(d["power_db"], 1),
            number(d["snr_db"], 1), number(d["latitude"], 6), number(d["longitude"], 6),
            data.t("emitter" if own else "receiver") if d["latitude"] is not None else "",
            _cell(d["detail"]), _cell(d["transcript"]), _cell(d["node"] or data.t("server")),
            d["session"] or "", json.dumps(d["meta"], ensure_ascii=False)])
    # The mark at the start tells Excel it is UTF-8
    return out.getvalue().encode("utf-8-sig", "replace")


# --- KML -------------------------------------------------------------------

_KML_STYLES = {    # colours are aabbggrr; icons are Google Earth's own
    "aircraft": ("fff39621", "airports"),
    "vessels": ("ff50af4c", "marina"),
    "drones": ("ff3643f4", "heliport"),
    "operators": ("ff0098ff", "man"),
    "meshtastic": ("ffbc47ab", "ranger_station"),
    "alerts": ("ff0000ff", "caution"),
    "sensor": ("fff6b629", "target"),
}


def _x(value):
    return escape(_XML_ILLEGAL.sub("", str(value)))


def altitude_speed(d):
    """("1200 m", "12 m/s") as text, empty when unknown."""
    meta = d["meta"]

    def get(field, unit):
        try:
            return f"{float(meta[field]):.0f} {unit}"
        except (KeyError, TypeError, ValueError):
            return ""
    if d["category"] == "aircraft":
        return get("altitude", "ft"), get("speed", "kt")
    if d["category"] == "vessels":
        return "", get("speed_kn", "kn")
    return get("geodetic_alt_m", "m"), get("speed_ms", "m/s")


def _kml(data):
    t = data.t

    def iso(ts):
        return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")

    def point(name, style, lat, lon, lines=(), when=None):
        stamp = f"<TimeStamp><when>{iso(when)}</when></TimeStamp>" if when else ""
        text = "\n".join(line for line in lines if line)
        return (f"<Placemark><name>{_x(name)}</name><description>{_x(text)}</description>"
                f"{stamp}<styleUrl>#{style}</styleUrl>"
                f"<Point><coordinates>{lon:.6f},{lat:.6f}</coordinates></Point></Placemark>")

    def clock(ts):
        return f"{datetime.fromtimestamp(ts):%Y-%m-%d %H:%M:%S}"

    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f'<name>SDRTAK {datetime.now():%Y-%m-%d %H:%M}{" DEMO" if data.demo else ""}</name>']
    for name, (color, icon) in _KML_STYLES.items():
        out.append(
            f'<Style id="{name}"><IconStyle><color>{color}</color><Icon><href>'
            f'http://maps.google.com/mapfiles/kml/shapes/{icon}.png</href></Icon></IconStyle>'
            f'<LineStyle><color>{color}</color><width>2</width></LineStyle>'
            f'<PolyStyle><color>20{color[2:]}</color></PolyStyle></Style>')

    def folder(name, marks):
        if marks:
            out.append(f"<Folder><name>{_x(name)}</name>{''.join(marks)}</Folder>")

    groups = {}
    for (category, entity, operator), track in data.tracks().items():
        d, points = track["last"], track["points"]
        style = "operators" if operator else category
        name = f"{t('Operator of')} {track['name']}" if operator else track["name"]
        altitude, speed = altitude_speed(d)
        marks = groups.setdefault(style, [])
        marks.append(point(name, style, points[-1][1], points[-1][2], [
            f"ID: {entity.split(':', 1)[1]}",
            altitude and f"{t('Altitude')}: {altitude}",
            speed and f"{t('Speed')}: {speed}",
            f"{t('First seen')}: {clock(points[0][0])}",
            f"{t('Last seen')}: {clock(d['ts_epoch'])}"], d["ts_epoch"]))
        if len(points) > 1:
            line = " ".join(f"{lon:.6f},{lat:.6f}" for _, lat, lon in points)
            marks.append(
                f"<Placemark><name>{_x(t('Track'))}: {_x(name)}</name>"
                f"<TimeSpan><begin>{iso(points[0][0])}</begin>"
                f"<end>{iso(points[-1][0])}</end></TimeSpan><styleUrl>#{style}</styleUrl>"
                f"<LineString><tessellate>1</tessellate><coordinates>{line}</coordinates>"
                f"</LineString></Placemark>")
    for style, title in (("drones", "Drones"), ("operators", "Operators"),
                         ("aircraft", "Aircraft"), ("vessels", "Vessels"),
                         ("meshtastic", "Meshtastic")):
        folder(t(title), groups.get(style))
    folder(t("Alerts"), [
        point(alerts.text_of(a, data.lang), "alerts", a["latitude"], a["longitude"],
              [clock(a["ts_epoch"])], a["ts_epoch"])
        for a in data.alerts if a["latitude"] is not None and a["longitude"] is not None])
    folder(t("Alert zones"), [
        f"<Placemark><name>{_x(name or 'Sensor')} ({radius} m)</name>"
        f"<styleUrl>#sensor</styleUrl><Polygon><outerBoundaryIs><LinearRing><coordinates>"
        + " ".join(f"{lo:.6f},{la:.6f}" for la, lo in circle(lat, lon, radius))
        + "</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>"
        for name, lat, lon, radius in data.zones()])
    if data.home:
        out.append(point("Sensor", "sensor", *data.home))
    out.append("</Document></kml>")
    return "\n".join(out).encode("utf-8")
