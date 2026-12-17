"""
Every text of the dashboard must have its Spanish translation.

Run:
    python3 tests/sw/test_i18n.py
"""

import ast
import os
import re
import sys
from html.parser import HTMLParser

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from dsp.ais import NAV_STATUS, SHIP_TYPES  # noqa: E402
from parsers.ble.remote_id import UA_TYPES  # noqa: E402
from web.categories import CATEGORY_LABELS  # noqa: E402
from web.export import _panel_spanish  # noqa: E402

STATIC = os.path.join(SRC, "web", "static")

# Written the same in both languages
SAME = set("""
sensor Sensor GPS DB DEMO Drones TPMS ISM LoRa Meshtastic CSV KML PDF ES EN CPU
Español English SNR ICAO Squawk MMSI ID BLE SSID BSSID(s) RSSI MACs SSIDs Apple
Hardware HELLO APPROVE CMD CFG RES DET STAT LOG CFGINFO SCANINFO ACK
""".split()) | {"ATAK / WinTAK", "LoRa / Meshtastic", "SNR (dB)", "RSSI (dB)", "Total A",
                "Total B", "1 min", "5 min", "30 min", "Lat, Lon"}

STRING = r"'(?:[^'\\\n]|\\.)*'"


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def between(text, start, end):
    start = text.index(start)
    return text[start:text.index(end, start)]


def strings(text):
    return [ast.literal_eval(s) for s in re.findall(STRING, text)]


def script_texts():
    app, alerts = read("app.js"), read("alerts.js")
    texts = []
    for code in (app, alerts):
        texts += strings("\n".join(re.findall(r"\bT\(\s*(" + STRING + ")", code)))
        # T(condition ? 'one' : 'other')
        for choice in re.findall(r"\bT\([^()'\n]*\?\s*('[^\n]*?')\)?[,)]", code):
            texts += strings(choice)
    texts += strings("\n".join(
        re.findall(r"_emptyRow\('[^']*', \d+, (" + STRING + ")", app)
        + re.findall(r"_renderSignalRows\('[^']*', rows, (" + STRING + ")", app)))
    tips = between(app, "const TAG_TIPS =", "function tipFor")
    texts += [s for s in strings(tips) if len(s) > 25]
    texts += [s for s in strings(between(alerts, "const _RULES", "let _alerts")) if " " in s]
    texts += strings("\n".join(re.findall(
        r": (" + STRING + ")", between(alerts, "const _KINDS", "async function"))))
    return texts


class PageTexts(HTMLParser):
    """What i18n.js looks for: descriptions whole, the rest text by text."""

    def __init__(self):
        super().__init__()
        self.texts, self.skip, self.desc = [], 0, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.texts += [attrs[k] for k in ("title", "placeholder") if attrs.get(k)]
        if tag in ("script", "title", "h1"):
            self.skip += 1
        if self.desc is not None:
            self.desc += self.get_starttag_text()
        if attrs.get("class") == "tab-desc":
            self.desc = ""

    def handle_endtag(self, tag):
        if tag in ("script", "title", "h1"):
            self.skip -= 1
        if self.desc is not None:
            if tag == "div":
                self.texts.append(" ".join(self.desc.split()))
                self.desc = None
            else:
                self.desc += f"</{tag}>"

    def handle_data(self, data):
        if self.desc is not None:
            self.desc += data
        elif not self.skip and re.search("[A-Za-z]{2}", data):
            self.texts.append(" ".join(data.split()))


def test_everything_is_translated():
    page = PageTexts()
    page.feed(read("index.html"))
    spanish = _panel_spanish()
    texts = set(page.texts) | set(script_texts()) | set(CATEGORY_LABELS.values()) \
        | set(SHIP_TYPES.values()) | set(NAV_STATUS.values()) | set(UA_TYPES.values())
    assert len(texts) > 350, f"only {len(texts)} texts found, the search is broken"
    missing = sorted(texts - set(spanish) - SAME)
    assert not missing, f"no Spanish for: {missing}"
    print(f"  [PASS] {len(texts)} texts, all in Spanish and English")


def test_placeholders_match():
    for english, text in _panel_spanish().items():
        assert sorted(re.findall(r"{\w+}", english)) == sorted(re.findall(r"{\w+}", text)), text
        assert sorted(re.findall(r"</?\w+>", english)) == sorted(re.findall(r"</?\w+>", text)), text
    print("  [PASS] values and tags survive the translation")


if __name__ == "__main__":
    test_everything_is_translated()
    test_placeholders_match()
    print("All translation tests passed")
