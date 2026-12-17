"""
The PDF report, drawn with matplotlib (which the project already needs).

A4 pages: totals and activity, alerts, map, and one list per category.
"""

import io
import math
import threading
import time
from datetime import datetime

from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from utils import alerts

from .categories import CATEGORY_ORDER
from .export import circle
from .loaders import CATEGORY_LOADERS, _load_ble_devices, _load_wifi_aps, _load_wifi_clients

MAX_ROWS = 60        # per table; the CSV has everything

_LOCK = threading.Lock()    # matplotlib's font cache is not thread-safe
_INK, _MUTED, _LINE, _BLUE, _RED = "#1b2430", "#66707c", "#d5dae0", "#1f6fb5", "#c0392b"
_COLORS = {"aircraft": _BLUE, "vessels": "#2e7d4f", "drones": _RED,
           "operators": "#c77700", "meshtastic": "#7b3f98"}
_LEGEND = {"drones": "Drones", "operators": "Operators", "aircraft": "Aircraft",
           "vessels": "Vessels", "meshtastic": "Meshtastic"}


def render(data):
    """PDF bytes for an export.Selection."""
    with _LOCK:
        return _Report(data).render()


class _Report:
    WIDTH, HEIGHT = 8.27, 11.69
    LEFT, RIGHT, TOP, BOTTOM = 0.09, 0.91, 0.94, 0.07
    ROW = 0.0165

    def __init__(self, data):
        self.data = data
        self.t = data.t
        self.pages = []
        self.y = 0

    def render(self):
        by_category, times, unique = {}, [], {}
        for d in self.data.detections():
            by_category.setdefault(d["category"], []).append(d)
            times.append(d["ts_epoch"])
            if d["entity"]:
                unique.setdefault(d["category"], set()).add(d["entity"])
        self._page()
        self._cover(by_category, times, unique)
        if times and not self.data.categories:
            self._alerts()
        tracks = self.data.tracks()
        if tracks:
            self._map(tracks)
        self._lists(by_category)

        footer = "SDRTAK"
        if self.data.demo:
            footer += "  ·  " + self.t("DEMO: invented or recorded data")
        out = io.BytesIO()
        with PdfPages(out, metadata={"Title": self.t("Radio activity report"),
                                     "Creator": "SDRTAK"}) as pdf:
            for i, fig in enumerate(self.pages, 1):
                fig.text(self.RIGHT, 0.035, f"{self.t('page')} {i} / {len(self.pages)}",
                         fontsize=7, color=_MUTED, ha="right")
                fig.text(self.LEFT, 0.035, footer, fontsize=7, color=_MUTED)
                pdf.savefig(fig)
        return out.getvalue()

    # -- layout: self.y is the pen, going down from TOP to BOTTOM --

    def _page(self):
        self.fig = Figure(figsize=(self.WIDTH, self.HEIGHT))
        self.pages.append(self.fig)
        self.y = self.TOP

    def _put(self, x, text, size=9, color=_INK, **kw):
        # Names heard on the air may hold "$", which matplotlib reads as maths
        self.fig.text(x, self.y, text, fontsize=size, color=color, va="top",
                      parse_math=False, **kw)

    def _line(self, text, size=9, color=_INK, gap=0.02, **kw):
        self._put(self.LEFT, text, size, color, **kw)
        self.y -= gap

    def _heading(self, text, room=0.1):
        if self.y - room < self.BOTTOM:
            self._page()
        self.y -= 0.012
        self._line(text, 12, weight="bold", gap=0.026)

    def _table(self, headers, widths, rows, right=(), count=None):
        """Text rows, cut to fit their column; continues on further pages.
        `count`: how many there are in all, if `rows` is not everything."""
        total = sum(widths)
        width = self.RIGHT - self.LEFT
        edges = [self.LEFT + width * sum(widths[:i]) / total for i in range(len(widths) + 1)]
        chars = [int(w / total * 105) for w in widths]

        def put_row(cells, color=_INK):
            for i, cell in enumerate(cells):
                cell = " ".join(str(cell if cell not in (None, "") else "–").split())
                if len(cell) > chars[i]:
                    cell = cell[:max(1, chars[i] - 1)] + "…"
                if i in right:
                    self._put(edges[i + 1] - 0.02, cell, 7.5, color, ha="right")
                else:
                    self._put(edges[i], cell, 7.5, color)
            self.y -= self.ROW

        def head():
            put_row([self.t(h) for h in headers], _MUTED)
            self.fig.add_artist(Line2D([self.LEFT, self.RIGHT], [self.y, self.y],
                                       color=_LINE, linewidth=0.6))
            self.y -= 0.005

        head()
        for cells in rows[:MAX_ROWS]:
            if self.y - self.ROW < self.BOTTOM:
                self._page()
                head()
            put_row(cells)
        left = (count or len(rows)) - min(len(rows), MAX_ROWS)
        if left:
            self._line(self.t("{n} more, see the CSV export").format(n=left), 7.5, _MUTED)
        self.y -= 0.008

    def _style(self, ax, grid="both"):
        ax.tick_params(labelsize=7, colors=_MUTED, length=0)
        ax.grid(axis=grid, color=_LINE, linewidth=0.5)
        ax.set_axisbelow(True)
        for side in ax.spines.values():
            side.set_visible(False)

    def _date(self, ts):
        fmt = "%Y-%m-%d %H:%M" if self.data.lang == "en" else "%d/%m/%Y %H:%M"
        return datetime.fromtimestamp(ts).strftime(fmt)

    def _clock(self, stamp):
        """2026-12-17T10:20:30.123 -> 17/12 10:20:30 (12-17 in English)"""
        if not stamp:
            return ""
        day = stamp[5:10] if self.data.lang == "en" else f"{stamp[8:10]}/{stamp[5:7]}"
        return f"{day} {stamp[11:19]}"

    # -- sections --

    def _cover(self, by_category, times, unique):
        data, t = self.data, self.t
        self._line(t("Radio activity report"), 18, weight="bold", gap=0.036)
        if data.demo:
            self._line(t("DEMO: invented or recorded data"), 10, _RED, weight="bold", gap=0.024)
        for name, value in (
                ("Period", f"{self._date(data.period[0])} – {self._date(data.period[1])}"
                 if data.period else "–"),
                ("Sensor position", f"{data.home[0]:.5f}, {data.home[1]:.5f}"
                 if data.home else t("unknown")),
                ("Generated", self._date(time.time()))):
            self._put(self.LEFT + 0.19, value)
            self._line(t(name), 9, _MUTED, gap=0.018)
        self._heading(t("Summary"))
        if not times:
            self._line(t("No detections in this period"), 9, _MUTED)
            return
        order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
        self._table(
            ("Category", "Detections", "Different devices", "Last seen"), (4, 2, 3, 3),
            [(data.label_of(c), len(rows), len(unique.get(c, ())) or "–",
              self._date(rows[-1]["ts_epoch"]))
             for c, rows in sorted(by_category.items(), key=lambda kv: order.get(kv[0], 99))],
            right=(1, 2))
        self._heading(t("Activity"), room=0.27)
        self._activity(times)

    def _activity(self, times):
        height, bins = 0.17, 48
        first = times[0]
        span = max(times[-1] - first, 60)
        counts = [0] * bins
        for ts in times:
            counts[min(bins - 1, int((ts - first) / span * bins))] += 1
        ax = self.fig.add_axes([self.LEFT + 0.05, self.y - height,
                                self.RIGHT - self.LEFT - 0.05, height])
        ax.bar([first + span * (i + 0.5) / bins for i in range(bins)], counts,
               span / bins * 0.82, color=_BLUE)
        ax.set_xlim(first, first + span)
        ticks = [first + span * i / 6 for i in range(7)]
        if span < 86400:
            fmt = "%H:%M"
        else:
            fmt = "%b %d %H:%M" if self.data.lang == "en" else "%d/%m %H:%M"
        ax.set_xticks(ticks)
        ax.set_xticklabels([datetime.fromtimestamp(x).strftime(fmt) for x in ticks])
        ax.set_ylabel(self.t("detections per interval"), fontsize=7, color=_MUTED)
        self._style(ax, grid="y")
        self.y -= height + 0.045

    def _alerts(self):
        found = self.data.alerts
        self._heading(f"{self.t('Alerts')} ({len(found)})")
        if not found:
            self._line(self.t("No alerts in this period"), 9, _MUTED)
            return
        self._table(("Date", "Alert", "Position"), (3, 9, 4), [
            (self._clock(datetime.fromtimestamp(a["ts_epoch"]).isoformat()),
             alerts.text_of(a, self.data.lang), _place(a["latitude"], a["longitude"]))
            for a in found])

    def _map(self, tracks):
        self._page()
        self._heading(self.t("Map"))
        points = [p[1:] for track in tracks.values() for p in track["points"]]
        lat0, lon0 = self.data.home or (sum(p[0] for p in points) / len(points),
                                        sum(p[1] for p in points) / len(points))
        km_per_lon = 111.195 * max(0.01, math.cos(math.radians(lat0)))

        def xy(lat, lon):
            return (lon - lon0) * km_per_lon, (lat - lat0) * 111.195

        def reach(some):
            return max(math.hypot(*xy(*p[1:])) for tr in some.values() for p in tr["points"])

        # Drones and ships get a plot of their own when there are aircraft far
        # beyond them: together they would all be one dot in the middle.
        plots = [tracks]
        near = {k: v for k, v in tracks.items() if k[0] != "aircraft"}
        if near and len(near) < len(tracks) and reach(near) < reach(tracks) / 3:
            plots = [near, {k: v for k, v in tracks.items() if k[0] == "aircraft"}]
        height = 0.385 if len(plots) == 2 else 0.56
        for chosen in plots:
            side = height * self.HEIGHT / self.WIDTH
            ax = self.fig.add_axes([0.5 - side / 2 + 0.03, self.y - height + 0.03,
                                    side - 0.03, height - 0.03])
            self._plot(ax, chosen, xy, max(reach(chosen) * 1.12, 0.2))
            self.y -= height + 0.02
        x = self.LEFT
        used = {"operators" if k[2] else k[0] for k in tracks}
        for key, label in _LEGEND.items():
            if key in used:
                self._put(x, "●", 8, _COLORS[key])
                self._put(x + 0.018, self.t(label), 8)
                x += 0.15
        self.y -= 0.018
        self._line(self.t("Only what reports its own position is drawn."), 7.5, _MUTED)

    def _plot(self, ax, tracks, xy, reach):
        ax.set_xlim(-reach, reach)
        ax.set_ylim(-reach, reach)
        ax.set_aspect("equal")
        for _, lat, lon, radius in self.data.zones():
            ax.plot(*zip(*(xy(*p) for p in circle(lat, lon, radius))), color=_MUTED,
                    linewidth=0.8, linestyle=(0, (4, 3)))
        if self.data.home:
            ax.plot(0, 0, "P", color=_INK, markersize=7)
        for (category, _, operator), track in tracks.items():
            color = _COLORS.get("operators" if operator else category, _MUTED)
            line = [xy(*p[1:]) for p in track["points"]]
            ax.plot(*zip(*line), color=color, linewidth=0.9, alpha=0.6)
            ax.plot(*line[-1], "^" if operator else "o", color=color, markersize=4.5)
            if len(tracks) <= 30 and not operator:
                ax.annotate(track["name"][:22], line[-1], xytext=(4, 4), fontsize=6.5,
                            textcoords="offset points", color=_INK, parse_math=False)
        ax.set_xlabel(self.t("east of the centre (km)"), fontsize=7, color=_MUTED)
        ax.set_ylabel(self.t("north of the centre (km)"), fontsize=7, color=_MUTED)
        self._style(ax)

    def _lists(self, by_category):
        def seen_things(r):
            return (r["id"], self._known(r), r["protocol"], r["count"], self._clock(r["last_seen"]))

        def drone(r):
            name = r["serial"] or r["protocol"] or r["key"]
            lat, lon = r["last_lat"], r["last_lon"]
            if r["signal_type"] == "RemoteID-operator":
                name = f"{self.t('Operator of')} {name}"
                lat, lon = r["op_lat"], r["op_lon"]
            return (name, self._known(r), _unit(r["altitude_m"], "m"),
                    _unit(r["speed_ms"], "m/s"), _place(lat, lon), self._clock(r["last_seen"]))

        # category: headers, column widths, row -> cells, right-aligned columns
        tables = {
            "voice": (("Time", "Type", "Channel", "Transcript"), (3, 2, 2, 9),
                      lambda r: (self._clock(r["timestamp"]), r["signal_type"], r["channel"],
                                 r["transcript"]), ()),
            "drones": (("ID", "Known as", "Altitude", "Speed", "Position", "Last seen"),
                       (5, 3, 2, 2, 4, 3),
                       drone, ()),
            "aircraft": (("ID", "Callsign", "Altitude", "Speed", "Position", "Last seen"),
                         (2, 3, 2, 2, 4, 3),
                         lambda r: (r["icao"], r["callsign"], _unit(r["altitude_ft"], "ft"),
                                    _unit(r["speed_kt"], "kt"),
                                    _place(r["latitude"], r["longitude"]),
                                    self._clock(r["last_seen"])), ()),
            "vessels": (("ID", "Name", "Type", "Destination", "Position", "Last seen"),
                        (3, 4, 3, 3, 4, 3),
                        lambda r: (r["mmsi"], r["name"], self.t(r["ship_type"] or ""), r["destination"],
                                   _place(r["latitude"], r["longitude"]),
                                   self._clock(r["last_seen"])), ()),
            "keyfobs": (("ID", "Known as", "Protocol", "Count", "Last seen"),
                        (4, 3, 3, 2, 3), seen_things, (3,)),
            "tpms": (("ID", "Known as", "Protocol", "Count", "Last seen"),
                     (4, 3, 3, 2, 3), seen_things, (3,)),
            "jamming": (("Time", "Band", "Frequency (MHz)"), (3, 4, 3),
                        lambda r: (self._clock(r["timestamp"]), r["channel"],
                                   f"{r['frequency_mhz']:.3f}"), ()),
            "rogue": (("Time", "Type", "Subject", "Detail"), (3, 3, 4, 6),
                      lambda r: (self._clock(r["timestamp"]), r["signal_type"], r["subject"],
                                 r["detail"]), ()),
        }
        for category in CATEGORY_ORDER:
            rows = by_category.get(category)
            if not rows:
                continue
            if category == "devices":
                self._devices()
            elif category in tables:
                headers, widths, cells, right = tables[category]
                found = CATEGORY_LOADERS[category](rows)
                if found:
                    # Lists of events stop at 200 rows; lists of devices don't
                    count = len(rows) if headers[0] == "Time" else len(found)
                    self._heading(f"{self.data.label_of(category)} ({count})")
                    self._table(headers, widths, [cells(r) for r in found], right, count)

    def _known(self, row):
        for key in row.get("entities") or [row.get("entity")]:
            if key in self.data.known:
                return self.data.known[key]["name"]
        return ""

    def _devices(self):
        """WiFi and Bluetooth, from the store that follows them over time."""
        out = self.data.output_dir
        since = datetime.fromtimestamp(self.data.period[0]).isoformat()

        def show(title, headers, widths, rows, seen, cells, right=()):
            rows = [r for r in rows if (r[seen] or "") >= since
                    and not (self.data.hide_known and self._known(r))]
            if rows:
                self._heading(f"{self.t(title)} ({len(rows)})")
                self._table(headers, widths, [cells(r) for r in rows], right)

        show("WiFi networks", ("Network", "Known as", "Security", "Vendor", "Last seen"),
             (4, 3, 2, 3, 3), _load_wifi_aps(out), "last_seen",
             lambda r: (r["label"], self._known(r), r["crypto"], r["manufacturer"],
                        self._clock(r["last_seen"])))
        for title, load in (("WiFi clients", _load_wifi_clients),
                            ("Bluetooth devices", _load_ble_devices)):
            show(title, ("Device", "Known as", "Vendor", "Messages", "Last seen"),
                 (4, 3, 3, 2, 3), load(out), "last_session",
                 lambda r: (r["label"], self._known(r), r["manufacturer"],
                            r["total_probes"], self._clock(r["last_session"])), right=(3,))


def _place(lat, lon):
    return f"{lat:.5f}, {lon:.5f}" if lat is not None and lon is not None else ""


def _unit(value, unit):
    return f"{value:.0f} {unit}" if value is not None else ""
