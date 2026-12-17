#!/usr/bin/env python3
"""
TAK Server integration — stream CoT (Cursor on Target) events over SSL.

Handles certificate enrollment and persistent streaming connection to TAK Server.
Each signal detection is sent as a CoT event, appearing as a marker on ATAK maps.
"""

import base64
import glob
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4
from xml.sax.saxutils import escape


# CoT event type mapping per signal type
COT_TYPES = {
    "PMR446": "a-n-G-E-S",      # neutral ground electronic signals
    "keyfob": "a-n-G-E-S",      # neutral ground electronic signals
    "tpms": "a-n-G-E-V",        # neutral ground vehicle
    "gsm": "a-n-G-E-S",         # neutral ground electronic signals
    "lte": "a-n-G-E-S",         # neutral ground electronic signals
    "adsb": "a-n-A-C-F",        # neutral airborne civilian fixed-wing
    "ADS-B": "a-n-A-C-F",       # neutral airborne civilian fixed-wing
    "RemoteID": "a-n-A-C-F",    # neutral airborne civilian (drone)
    "RemoteID-operator": "a-f-G-E-S",  # friendly ground (drone operator)
    "DroneVideo": "a-n-A-C-F",      # neutral airborne (drone video link)
    "ais": "a-n-S-X",           # neutral surface vessel
    "pocsag": "a-n-G-E-S",      # neutral ground electronic signals
    "wifi": "a-n-G-E-S",        # neutral ground electronic signals
    "bluetooth": "a-n-G-E-S",   # neutral ground electronic signals
}

# How long a CoT marker stays on the map before going stale (seconds)
STALE_SECONDS = {
    "keyfob": 60,
    "tpms": 60,
    "adsb": 60,
    "ais": 120,
    "RemoteID": 30,
    "RemoteID-operator": 30,
    "DroneVideo": 60,
    "PMR446": 300,
    "gsm": 300,
    "lte": 300,
    "wifi": 120,
    "bluetooth": 120,
    "pocsag": 120,
}


def parse_tak_config(config_dir: str) -> dict:
    """Parse TAK connection info from enrollment data package config.pref."""
    config_pref = os.path.join(config_dir, "config.pref")
    if not os.path.exists(config_pref):
        raise FileNotFoundError(f"TAK config not found: {config_pref}")

    tree = ET.parse(config_pref)
    root = tree.getroot()

    config = {}
    for pref in root.findall("preference"):
        name = pref.get("name")
        if name == "cot_streams":
            for entry in pref.findall("entry"):
                key = entry.get("key")
                val = entry.text
                if key == "connectString0" and val:
                    parts = val.split(":")
                    config["host"] = parts[0]
                    config["port"] = int(parts[1])
                    config["protocol"] = parts[2] if len(parts) > 2 else "ssl"
                elif key == "caPassword0":
                    config["ca_password"] = val
        elif name == "com.atakmap.app_preferences":
            for entry in pref.findall("entry"):
                key = entry.get("key")
                val = entry.text
                if key == "apiCertEnrollmentPort":
                    config["enrollment_port"] = int(val)

    return config


def _run_openssl(args) -> subprocess.CompletedProcess:
    """Run the openssl CLI, with a readable error when it isn't installed."""
    # Windows has no openssl of its own, but Git for Windows brings one
    git = os.path.join(os.environ.get("ProgramFiles", ""), "Git", "usr", "bin",
                       "openssl.exe")
    exe = shutil.which("openssl") or (git if os.path.exists(git) else "openssl")
    try:
        return subprocess.run([exe] + args, capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError("the openssl command is not installed (or not on PATH)")


def extract_ca_pem(p12_path: str, password: str, output_path: str) -> str:
    """Extract CA certificate from PKCS#12 to PEM format using openssl."""
    if os.path.exists(output_path):
        return output_path

    # Try standard openssl first, then with -legacy for OpenSSL 3.x
    for extra_args in [[], ["-legacy"]]:
        result = _run_openssl(
            ["pkcs12", "-in", p12_path, "-out", output_path,
             "-nokeys", "-passin", f"pass:{password}"] + extra_args)
        if result.returncode == 0:
            return output_path

    # openssl may leave an empty output file behind, which the early return
    # above would take for a good certificate on the next run.
    if os.path.exists(output_path):
        os.remove(output_path)
    raise RuntimeError(f"Failed to extract CA cert: {result.stderr}")


def find_ca_pem(config_dir: str, password: str = "atakatak") -> Optional[str]:
    """Return the CA certificate in `config_dir` as PEM, or None.

    Accepts ca.pem / ca-trusted.pem, the caCert.p12 of a TAK Server data
    package, or the truststore*.p12 that OpenTAKServer hands out.
    """
    ca_pem = os.path.join(config_dir, "ca.pem")
    for path in (ca_pem, os.path.join(config_dir, "ca-trusted.pem")):
        if os.path.exists(path):
            return path
    for path in sorted(glob.glob(os.path.join(config_dir, "*.p12"))):
        if _is_ca_bundle(path):
            return extract_ca_pem(path, password, ca_pem)
    return None


def _is_ca_bundle(p12_path: str) -> bool:
    """True for a .p12 that holds the server's CA, not a client identity."""
    name = os.path.basename(p12_path).lower()
    return name.startswith("cacert") or name.startswith("truststore")


def _cert_to_pem(text: str) -> Optional[str]:
    """Normalize a certificate (PEM, or bare base64 DER) to PEM."""
    found = re.search(
        r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", text, re.S)
    if found:
        return found.group(0) + "\n"
    body = "".join(text.split())
    try:
        der = base64.b64decode(body, validate=True)
    except ValueError:
        return None
    # DER certificates are an ASN.1 SEQUENCE with a long-form length
    if der[:2] not in (b"\x30\x82", b"\x30\x81"):
        return None
    lines = "\n".join(body[i:i + 64] for i in range(0, len(body), 64))
    return f"-----BEGIN CERTIFICATE-----\n{lines}\n-----END CERTIFICATE-----\n"


def parse_enrollment_response(body: bytes) -> Optional[str]:
    """Signed client certificate (PEM) from a signClient/v2 text answer.

    TAK Server 5.x and OpenTAKServer answer JSON ({"signedCert", "ca0"...}) or
    XML (<enrollment><signedCert>...), depending on the Accept header. Returns
    None for anything else, such as the PKCS#12 older servers send.
    """
    try:
        text = body.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    signed = None
    if text.startswith("{"):
        try:
            signed = json.loads(text).get("signedCert")
        except ValueError:
            return None
    elif text.startswith("<"):
        try:
            signed = ET.fromstring(text).findtext(".//signedCert")
        except ET.ParseError:
            return None
    elif "BEGIN CERTIFICATE" in text:
        signed = text
    return _cert_to_pem(signed) if isinstance(signed, str) else None


def _enrollment_context(host: str, port: int, ca_pem: str,
                        insecure: bool) -> ssl.SSLContext:
    """TLS context for the enrollment API, which is sent the user's password.

    The API may use a public certificate or one signed by the TAK CA, so both
    are tried. An unverifiable server is refused unless `insecure` is set.
    """
    public = ssl.create_default_context()
    private = ssl.create_default_context()
    private.check_hostname = False  # TAK certs often use internal names
    if ca_pem and os.path.exists(ca_pem):
        private.load_verify_locations(cafile=ca_pem)
    for ctx in (public, private):
        try:
            with socket.create_connection((host, port), timeout=10) as sock:
                with ctx.wrap_socket(sock, server_hostname=host):
                    return ctx
        except ssl.SSLError:
            continue
    if not insecure:
        raise RuntimeError(
            "the server's certificate is not signed by a known CA or by the one "
            "in the TAK directory, so your password was not sent. Check the CA "
            "file, or use --insecure if you trust this network")
    print("[TAK] WARNING: server certificate not verified (--insecure)")
    private.verify_mode = ssl.CERT_NONE
    return private


def _csr_subject(base_url: str, username: str, headers: dict, ctx) -> str:
    """openssl -subj for the CSR. Servers require the CN to be the username;
    some also want the O / OU they publish in tls/config."""
    import urllib.request

    def quoted(value):
        return value.replace("\\", "\\\\").replace("/", "\\/")

    entries = []
    try:
        req = urllib.request.Request(f"{base_url}/Marti/api/tls/config",
                                     headers=headers)
        with urllib.request.urlopen(req, context=ctx, timeout=10) as response:
            root = ET.fromstring(response.read())
        for el in root.iter():
            if el.tag.rsplit("}", 1)[-1] == "nameEntry" and el.get("name") in ("O", "OU"):
                entries.append((el.get("name"), el.get("value") or ""))
    except Exception:
        pass  # optional: plenty of servers accept a CN-only request
    return "".join(f"/{k}={quoted(v)}" for k, v in entries if v) + f"/CN={quoted(username)}"


def enroll_client_cert(
    host: str,
    port: int,
    ca_pem: str,
    username: str,
    password: str,
    cert_dir: str,
    uid: str,
    insecure: bool = False,
) -> tuple:
    """Enroll for a client certificate from TAK Server or OpenTAKServer.

    Posts a CSR to the enrollment API with Basic auth.
    Returns (cert_pem_path, key_pem_path).
    """
    import urllib.error
    import urllib.parse
    import urllib.request

    cert_path = os.path.join(cert_dir, "client.pem")
    key_path = os.path.join(cert_dir, "client.key")

    if os.path.exists(cert_path) and os.path.exists(key_path):
        print(f"[TAK] Client cert already exists: {cert_path}")
        return cert_path, key_path

    csr_path = os.path.join(cert_dir, "client.csr")
    p12_tmp = os.path.join(cert_dir, "client.p12.tmp")
    base_url = f"https://{host}:{port}"
    auth = base64.b64encode(f"{username}:{password}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}"}

    enrolled = False
    try:
        ctx = _enrollment_context(host, port, ca_pem, insecure)

        # Generate key pair + CSR
        result = _run_openssl(
            ["req", "-new", "-newkey", "rsa:2048", "-nodes",
             "-keyout", key_path, "-out", csr_path,
             "-subj", _csr_subject(base_url, username, headers, ctx)])
        if result.returncode != 0:
            raise RuntimeError(f"could not create the key: {result.stderr.strip()}")
        os.chmod(key_path, 0o600)
        with open(csr_path) as f:
            csr = f.read()

        # POST CSR to enrollment endpoint
        query = urllib.parse.urlencode({"clientUID": uid, "version": "3"})
        req = urllib.request.Request(
            f"{base_url}/Marti/api/tls/signClient/v2?{query}",
            data=csr.encode(), method="POST",
            headers=dict(headers, **{"Content-Type": "application/pkcs10",
                                     "Accept": "application/json"}))
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=30) as response:
                body = response.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RuntimeError("wrong username or password")
            detail = e.read().decode("utf-8", "replace").strip()[:200]
            raise RuntimeError(f"HTTP {e.code} {detail}")

        pem = parse_enrollment_response(body)
        if pem:
            with open(cert_path, "w") as f:
                f.write(pem)
            enrolled = True
        else:
            # Older servers return PKCS#12 (try empty password, then atakatak)
            with open(p12_tmp, "wb") as f:
                f.write(body)
            for pwd, extra in [(p, e) for p in ("", "atakatak")
                               for e in ([], ["-legacy"])]:
                if _run_openssl(["pkcs12", "-in", p12_tmp, "-out", cert_path,
                                 "-nokeys", "-passin", f"pass:{pwd}"]
                                + extra).returncode == 0:
                    enrolled = True
                    break
        if not enrolled:
            raise RuntimeError("the server's answer held no client certificate")
    except (RuntimeError, OSError) as e:
        raise RuntimeError(f"Enrollment failed: {e}") from e
    finally:
        # A leftover key or half-written cert would look enrolled next time
        leftovers = [csr_path, p12_tmp]
        if not enrolled:
            leftovers += [key_path, cert_path]
        for path in leftovers:
            if os.path.exists(path):
                os.remove(path)

    print(f"[TAK] Client cert enrolled: {cert_path}")
    return cert_path, key_path


# Characters XML 1.0 cannot carry, not even escaped
_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def xml_text(value) -> str:
    """Escape text received over the air (ship, WiFi or BLE names, serials)
    for CoT. One bare & makes the server drop the event."""
    text = _XML_ILLEGAL.sub("", str(value))
    return escape(text, {'"': "&quot;"})


def detection_to_cot(detection, callsign: str = "SDR", tag: str = "") -> Optional[str]:
    """Convert a SignalDetection to CoT XML string.

    `tag` goes in front of the marker's name ("[DEMO] ..."), and into its uid
    so that a demo can't overwrite a real marker.
    Returns None if the detection has no GPS coordinates.
    """
    lat = detection.latitude
    lon = detection.longitude
    if lat is None or lon is None:
        return None

    now = datetime.now(timezone.utc)
    stale_s = STALE_SECONDS.get(detection.signal_type) or STALE_SECONDS.get(detection.signal_type.lower(), 120)
    stale = now + timedelta(seconds=stale_s)
    time_fmt = "%Y-%m-%dT%H:%M:%SZ"

    cot_type = COT_TYPES.get(detection.signal_type) or COT_TYPES.get(detection.signal_type.lower(), "a-u-G")

    # UID groups detections by signal source
    freq_mhz = detection.frequency_hz / 1e6
    if detection.channel:
        uid = f"sdr-{detection.signal_type}-{detection.channel}"
    else:
        uid = f"sdr-{detection.signal_type}-{freq_mhz:.3f}"
    if tag:
        uid = f"{tag}-{uid}"

    # Parse metadata for rich display
    meta = {}
    if detection.metadata:
        try:
            meta = json.loads(detection.metadata)
        except (json.JSONDecodeError, TypeError):
            pass

    # Contact callsign shown on ATAK map — use target name when available
    if detection.signal_type == "AIS":
        name = (meta.get("name") or "").strip()
        mmsi = meta.get("mmsi", detection.channel or "")
        contact = name if name else f"MMSI {mmsi}"
    elif detection.signal_type in ("adsb", "ADS-B"):
        callsign = (meta.get("callsign") or "").strip()
        contact = callsign if callsign else f"ICAO {detection.channel or freq_mhz:.3f}"
    elif detection.signal_type == "RemoteID":
        ua_type = meta.get("ua_type", "Drone")
        drone_id = meta.get("drone_id", detection.channel or "?")
        alt = meta.get("geodetic_alt_m")
        alt_str = f" {alt:.0f}m" if alt is not None else ""
        contact = f"{drone_id} {ua_type}{alt_str}"
    elif detection.signal_type == "RemoteID-operator":
        drone_id = meta.get("drone_id", detection.channel or "?")
        op_id = meta.get("operator_id", "")
        contact = f"Operator {op_id or drone_id}"
    else:
        contact = detection.signal_type
        if detection.channel:
            contact += f" {detection.channel}"
        contact += f" {freq_mhz:.3f}MHz"
    if tag:
        contact = f"{tag} {contact}"

    # Remarks with signal metadata
    remarks = f"SNR: {detection.snr_db:.1f} dB | Power: {detection.power_db:.1f} dBFS"
    for k, v in meta.items():
        if k not in ("transcription",):
            remarks += f" | {k}: {v}"

    return (
        f'<event version="2.0" uid="{xml_text(uid)}" type="{cot_type}" '
        f'time="{now.strftime(time_fmt)}" start="{now.strftime(time_fmt)}" '
        f'stale="{stale.strftime(time_fmt)}" how="m-g">'
        f'<point lat="{lat}" lon="{lon}" hae="0" ce="9999999" le="9999999"/>'
        f'<detail>'
        f'<contact callsign="{xml_text(contact)}"/>'
        f'<remarks>{xml_text(remarks)}</remarks>'
        f'</detail>'
        f'</event>'
    )


def trail_to_cot(device_uid: str, positions: list,
                 signal_type: str = "", stale_s: int = 300) -> Optional[str]:
    """Generate a CoT drawing shape (polyline) for a device movement trail.

    Args:
        device_uid: Unique device identifier (used as CoT UID)
        positions: List of (lat, lon, timestamp_str) tuples
        signal_type: Signal type for color coding
        stale_s: How long the trail stays on the map

    Returns:
        CoT XML string, or None if fewer than 2 positions
    """
    if len(positions) < 2:
        return None

    now = datetime.now(timezone.utc)
    stale = now + timedelta(seconds=stale_s)
    time_fmt = "%Y-%m-%dT%H:%M:%SZ"

    uid = f"sdr-trail-{device_uid}"

    # Use centroid as the point
    avg_lat = sum(p[0] for p in positions) / len(positions)
    avg_lon = sum(p[1] for p in positions) / len(positions)

    # Build link line for ATAK drawing
    # ATAK uses <link> elements inside <detail> for polyline vertices
    links = ""
    for lat, lon, _ in positions:
        links += f'<link point="{lat},{lon},0"/>'

    # Color: red for voice, cyan for BLE, blue for WiFi, yellow for RF
    color_map = {
        "BLE-Adv": "ffff8800",   # orange
        "WiFi-Probe": "ff0088ff", # blue
        "tpms": "ff00ffff",      # cyan
        "keyfob": "ff00ff00",    # green
        "RemoteID": "ffff0000",  # red
    }
    color = color_map.get(signal_type, "ffffff00")  # yellow default

    label = xml_text(f"Trail: {device_uid[:20]}")
    return (
        f'<event version="2.0" uid="{xml_text(uid)}" type="u-d-f" '
        f'time="{now.strftime(time_fmt)}" start="{now.strftime(time_fmt)}" '
        f'stale="{stale.strftime(time_fmt)}" how="m-g">'
        f'<point lat="{avg_lat}" lon="{avg_lon}" hae="0" ce="9999999" le="9999999"/>'
        f'<detail>'
        f'<contact callsign="{label}"/>'
        f'<shape><polyline closed="false">{links}</polyline></shape>'
        f'<strokeColor value="{color}"/>'
        f'<strokeWeight value="3"/>'
        f'<remarks>Trail: {len(positions)} points, {xml_text(signal_type)}</remarks>'
        f'</detail>'
        f'</event>'
    )


class TrailTracker:
    """Tracks device positions over time for movement trail visualization.

    Accumulates per-device position history from SignalDetections.
    Generates CoT trail polylines for ATAK when enough movement is detected.
    """

    MIN_POSITIONS = 3       # Minimum positions before generating a trail
    MIN_MOVEMENT_M = 10.0   # Minimum movement in meters to create trail
    MAX_POSITIONS = 100     # Ring buffer size per device

    def __init__(self, tak_client=None):
        self.tak_client = tak_client
        # device_uid → [(lat, lon, timestamp_str), ...]
        self._trails = {}

    def _device_uid(self, detection) -> Optional[str]:
        """Extract a stable device identifier from a detection."""
        sig = detection.signal_type
        try:
            meta = json.loads(detection.metadata) if detection.metadata else {}
        except (json.JSONDecodeError, TypeError):
            meta = {}

        if sig == "BLE-Adv":
            return meta.get("persona_id") or detection.channel
        elif sig == "WiFi-Probe":
            return meta.get("persona_id") or detection.device_id
        elif sig == "tpms":
            return meta.get("sensor_id")
        elif sig == "RemoteID":
            return meta.get("drone_id") or detection.channel
        elif sig == "keyfob":
            return meta.get("data_hex")
        elif sig in ("ADS-B", "adsb"):
            return meta.get("icao") or detection.channel
        elif sig == "AIS":
            return meta.get("mmsi") or detection.channel
        return None

    @staticmethod
    def _haversine_m(lat1, lon1, lat2, lon2):
        """Approximate distance in meters between two lat/lon points."""
        import math
        R = 6371000
        dlat = math.radians(lat2 - lat1)
        dlon = math.radians(lon2 - lon1)
        a = (math.sin(dlat/2)**2 +
             math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
             math.sin(dlon/2)**2)
        return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

    def on_detection(self, detection):
        """Process a detection and update trails. Send CoT if trail is ready."""
        lat = detection.latitude
        lon = detection.longitude
        if lat is None or lon is None or (lat == 0 and lon == 0):
            return

        uid = self._device_uid(detection)
        if not uid:
            return

        # Add to trail
        if uid not in self._trails:
            self._trails[uid] = []
        trail = self._trails[uid]

        # Check for duplicate position (within 1m)
        if trail:
            last_lat, last_lon, _ = trail[-1]
            if self._haversine_m(lat, lon, last_lat, last_lon) < 1.0:
                return  # Same spot, skip

        trail.append((lat, lon, detection.timestamp))

        # Ring buffer
        if len(trail) > self.MAX_POSITIONS:
            self._trails[uid] = trail[-self.MAX_POSITIONS:]
            trail = self._trails[uid]

        # Check if trail meets criteria
        if len(trail) < self.MIN_POSITIONS:
            return

        # Total movement
        total_m = sum(
            self._haversine_m(trail[i][0], trail[i][1], trail[i+1][0], trail[i+1][1])
            for i in range(len(trail) - 1)
        )

        if total_m < self.MIN_MOVEMENT_M:
            return

        # Generate and send trail CoT
        if self.tak_client and self.tak_client.connected:
            cot = trail_to_cot(uid, trail, detection.signal_type)
            if cot:
                self.tak_client._send(cot)

    @property
    def active_trails(self) -> int:
        """Number of devices with active trails."""
        return sum(1 for t in self._trails.values() if len(t) >= self.MIN_POSITIONS)

    @property
    def trail_devices(self) -> list:
        """List of device UIDs with active trails."""
        return [uid for uid, t in self._trails.items() if len(t) >= self.MIN_POSITIONS]


def _cot_times(stale_s: int) -> str:
    """time / start / stale attributes for an event created now."""
    now = datetime.now(timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    stamp = now.strftime(fmt)
    stale = (now + timedelta(seconds=stale_s)).strftime(fmt)
    return f'time="{stamp}" start="{stamp}" stale="{stale}"'


def identity_cot(uid: str, callsign: str, position=(None, None)) -> str:
    """Position report that introduces this sensor to the server.

    Must be the first event on a connection: servers such as OpenTAKServer
    take the first event with a <contact> as the client's identity, which
    would otherwise be the first aircraft or drone we report.
    """
    lat, lon = position
    if lat is None or lon is None:
        lat = lon = 0.0
    return (
        f'<event version="2.0" uid="{xml_text(uid)}" type="a-f-G-E-S" '
        f'{_cot_times(120)} how="m-g">'
        f'<point lat="{lat}" lon="{lon}" hae="9999999.0" ce="9999999" le="9999999"/>'
        f'<detail>'
        f'<takv device="SDR sensor" platform="SDRTAK" os="Python" version="1"/>'
        f'<contact callsign="{xml_text(callsign)}"/>'
        f'<uid Droid="{xml_text(callsign)}"/>'
        f'<__group name="Cyan" role="Team Member"/>'
        f'</detail>'
        f'</event>'
    )


def chat_cot(sender_uid: str, callsign: str, text: str,
             position=(None, None)) -> str:
    """GeoChat message to everyone ("All Chat Rooms")."""
    lat, lon = position
    if lat is None or lon is None:
        lat = lon = 0.0
    room = "All Chat Rooms"
    msg_id = str(uuid4())
    uid, name = xml_text(sender_uid), xml_text(callsign)
    sent = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        f'<event version="2.0" uid="GeoChat.{uid}.{room}.{msg_id}" type="b-t-f" '
        f'{_cot_times(86400)} how="h-g-i-g-o">'
        f'<point lat="{lat}" lon="{lon}" hae="9999999.0" ce="9999999" le="9999999"/>'
        f'<detail>'
        f'<__chat parent="RootContactGroup" groupOwner="false" messageId="{msg_id}" '
        f'chatroom="{room}" id="{room}" senderCallsign="{name}">'
        f'<chatgrp uid0="{uid}" uid1="{room}" id="{room}"/></__chat>'
        f'<link uid="{uid}" type="a-f-G-E-S" relation="p-p"/>'
        f'<remarks source="BAO.F.ATAK.{uid}" to="{room}" time="{sent}">'
        f'{xml_text(text)}</remarks>'
        f'</detail>'
        f'</event>'
    )


def alert_cot(uid: str, text: str, lat: float, lon: float) -> str:
    """Red spot marker where an alert happened. Gone after ten minutes."""
    return (
        f'<event version="2.0" uid="{xml_text(uid)}" type="b-m-p-s-m" '
        f'{_cot_times(600)} how="m-g">'
        f'<point lat="{lat}" lon="{lon}" hae="9999999.0" ce="9999999" le="9999999"/>'
        f'<detail>'
        f'<contact callsign="{xml_text(text)}"/>'
        f'<color argb="-65536"/>'
        f'<usericon iconsetpath="COT_MAPPING_SPOTMAP/b-m-p-s-m/-65536"/>'
        f'<remarks>{xml_text(text)}</remarks>'
        f'</detail>'
        f'</event>'
    )


def delete_cot(uid: str) -> str:
    """Build a CoT delete event for the given UID."""
    now = datetime.now(timezone.utc)
    time_fmt = "%Y-%m-%dT%H:%M:%SZ"
    stale = now + timedelta(seconds=120)
    return (
        f'<event version="2.0" uid="{xml_text(uid)}" type="t-x-d-d" '
        f'time="{now.strftime(time_fmt)}" start="{now.strftime(time_fmt)}" '
        f'stale="{stale.strftime(time_fmt)}" how="m-g">'
        f'<point lat="0" lon="0" hae="0" ce="9999999" le="9999999"/>'
        f'<detail><link uid="{xml_text(uid)}" relation="none" type="none"/></detail>'
        f'</event>'
    )


class TAKClient:
    """Streaming CoT client for TAK Server over SSL/TLS.

    Thread-safe. Automatically reconnects on connection loss.
    """

    RECONNECT_INTERVAL = 10  # seconds between reconnect attempts
    DRAIN_INTERVAL = 2       # seconds between reads of what the server sends
    IDENTITY_INTERVAL = 60   # seconds between our own position reports

    def __init__(
        self,
        host: str,
        port: int,
        certfile: str,
        keyfile: str,
        cafile: str,
        callsign: str = "SDR",
    ):
        self.host = host
        self.port = port
        self.certfile = certfile
        self.keyfile = keyfile
        self.cafile = cafile
        self.callsign = callsign
        self.uid = f"sdr-{callsign}"
        # Optional fn() -> (lat, lon), so the sensor shows up where it is
        self.position_fn = None
        # Put before every name sent, e.g. "[DEMO]"
        self.tag = ""
        self._keepalive = None

        self._sock = None
        self._ssl_sock = None
        self._lock = threading.Lock()
        self._connected = False
        self._closing = False

    def connect(self):
        """Establish SSL connection to TAK Server."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_cert_chain(certfile=self.certfile, keyfile=self.keyfile)
        ctx.load_verify_locations(cafile=self.cafile)
        ctx.check_hostname = False  # TAK Server certs often use internal names
        ctx.verify_mode = ssl.CERT_REQUIRED

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(10)
        ssl_sock = ctx.wrap_socket(sock, server_hostname=self.host)
        ssl_sock.connect((self.host, self.port))

        with self._lock:
            self._sock = sock
            self._ssl_sock = ssl_sock
            self._connected = True

        print(f"[TAK] Connected to {self.host}:{self.port}")
        self.send_identity()
        if self._keepalive is None:
            self._keepalive = threading.Thread(
                target=self._keepalive_loop, daemon=True, name="tak-keepalive")
            self._keepalive.start()

    def position(self):
        """This sensor's (lat, lon), or (None, None)."""
        try:
            return self.position_fn() if self.position_fn else (None, None)
        except Exception:
            return None, None

    def send_identity(self) -> bool:
        return self._send(identity_cot(self.uid, self.callsign, self.position()))

    def send_chat(self, text: str) -> bool:
        """Post a message to everyone's chat in ATAK / WinTAK."""
        text = f"{self.tag} {text}".strip()
        return self._send(chat_cot(self.uid, self.callsign, text, self.position()))

    def send_alert(self, alert_id, text: str, lat=None, lon=None) -> bool:
        """Chat message to everyone, plus a marker if the place is known."""
        if not self.send_chat(f"\u26a0 {text}"):
            return False
        if lat is not None and lon is not None:
            self._send(alert_cot(f"{self.uid}-alert-{alert_id}",
                                 f"{self.tag} {text}".strip(), lat, lon))
        return True

    def _keepalive_loop(self):
        """Report our position now and then, and read (and drop) what the
        server sends: left unread it fills the socket and the server hangs up."""
        last_identity = time.time()
        while not self._closing:
            time.sleep(self.DRAIN_INTERVAL)
            self._drain()
            if time.time() - last_identity >= self.IDENTITY_INTERVAL:
                self.send_identity()
                last_identity = time.time()

    def _drain(self):
        # Under the send lock: OpenSSL can't read and write one connection
        # from two threads at once.
        with self._lock:
            if not self._connected:
                return
            try:
                self._ssl_sock.settimeout(0)
                while self._ssl_sock.recv(65536):
                    pass
                error = "closed by the server"
            except (ssl.SSLWantReadError, BlockingIOError):
                error = None
            except OSError as e:
                error = e
            finally:
                try:
                    self._ssl_sock.settimeout(10)
                except OSError:
                    pass
            if error is not None and not self._closing:
                print(f"[TAK] Connection lost: {error}")
                self._connection_lost()

    def _connection_lost(self):
        """Reconnect in the background. Caller holds self._lock."""
        self._connected = False
        threading.Thread(target=self._reconnect_loop, daemon=True).start()

    def send_detection(self, detection) -> bool:
        """Convert a SignalDetection to CoT and send it."""
        cot = detection_to_cot(detection, self.callsign, self.tag)
        if cot is None:
            return False
        return self._send(cot)

    def _send(self, cot_xml: str) -> bool:
        """Send CoT XML. Returns False on failure (will reconnect on next call)."""
        with self._lock:
            if not self._connected:
                return False
            try:
                self._ssl_sock.sendall((cot_xml + "\n").encode("utf-8"))
                return True
            except (socket.error, ssl.SSLError, OSError) as e:
                print(f"[TAK] Send failed: {e}")
                self._connection_lost()
                return False

    def _reconnect_loop(self):
        """Try to reconnect until successful or client is closed."""
        while not self._closing and not self._connected:
            time.sleep(self.RECONNECT_INTERVAL)
            if self._closing:
                break
            try:
                self._close_sockets()
                self.connect()
                print("[TAK] Reconnected")
                return
            except Exception as e:
                print(f"[TAK] Reconnect failed: {e}")

    def _close_sockets(self):
        """Close underlying sockets."""
        for s in (self._ssl_sock, self._sock):
            if s:
                try:
                    s.close()
                except Exception:
                    pass
        self._ssl_sock = None
        self._sock = None

    def close(self):
        """Close the connection."""
        self._closing = True
        with self._lock:
            self._connected = False
        self._close_sockets()

    @property
    def connected(self) -> bool:
        return self._connected


def _extract_p12_to_pem(p12_path: str, cert_out: str, key_out: str, password: str = "atakatak") -> bool:
    """Extract cert and key from a PKCS#12 file to PEM files."""
    if os.path.exists(cert_out) and os.path.exists(key_out):
        return True

    for extra in [[], ["-legacy"]]:
        r1 = _run_openssl(
            ["pkcs12", "-in", p12_path, "-nokeys",
             "-passin", f"pass:{password}", "-out", cert_out] + extra)
        r2 = _run_openssl(
            ["pkcs12", "-in", p12_path, "-nocerts", "-nodes",
             "-passin", f"pass:{password}", "-out", key_out] + extra)
        if r1.returncode == 0 and r2.returncode == 0:
            os.chmod(key_out, 0o600)
            return True

    # Empty files left by a failed run would pass for real ones next time
    for path in (cert_out, key_out):
        if os.path.exists(path):
            os.remove(path)
    return False


def setup_tak(config_dir: str, callsign: str = "SDR") -> Optional[TAKClient]:
    """Set up TAK client from certificate directory.

    Looks for client cert/key (PEM or P12) and CA cert, then connects.
    Falls back to config.pref for host/port if available, otherwise uses
    default TAK Server port 8089 with host from CA cert.
    Returns None if certs are missing.
    """
    # Parse config.pref if available, otherwise use defaults
    config_pref = os.path.join(config_dir, "config.pref")
    if os.path.exists(config_pref):
        config = parse_tak_config(config_dir)
        host = config["host"]
        port = config["port"]
        ca_password = config.get("ca_password", "atakatak")
    else:
        host = os.environ.get("TAK_HOST")
        port = int(os.environ.get("TAK_PORT", "8089"))
        ca_password = os.environ.get("TAK_CA_PASSWORD", "atakatak")
        if not host:
            print("[TAK] No config.pref found and TAK_HOST not set in .env")
            return None

    # Find or extract CA cert
    ca_pem = find_ca_pem(config_dir, ca_password)
    if not ca_pem:
        print("[TAK] No CA cert found in", config_dir)
        return None

    # Find or extract client cert + key
    cert_path = os.path.join(config_dir, "client.pem")
    key_path = os.path.join(config_dir, "client.key")

    if not os.path.exists(cert_path) or not os.path.exists(key_path):
        # Try to extract from any .p12 that looks like a client cert
        p12_files = [f for f in glob.glob(os.path.join(config_dir, "*.p12"))
                     if not _is_ca_bundle(f)]
        if p12_files:
            p12 = p12_files[0]
            print(f"[TAK] Extracting client cert from {os.path.basename(p12)}")
            if not _extract_p12_to_pem(p12, cert_path, key_path, ca_password):
                print("[TAK] Failed to extract client cert from p12")
                return None
        else:
            print("[TAK] No client cert found. Place a .p12 or client.pem + client.key in", config_dir)
            return None

    client = TAKClient(
        host=host,
        port=port,
        certfile=cert_path,
        keyfile=key_path,
        cafile=ca_pem,
        callsign=callsign,
    )

    try:
        client.connect()
    except Exception as e:
        print(f"[TAK] Connection failed: {e}")
        print("[TAK] Detections will be logged to the local DB only.")
        return None

    return client
