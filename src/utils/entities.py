"""
Who sent a detection: a stable key per aircraft, vessel, drone, phone...

The known-devices list, the alerts and the exports all name things by these
keys, e.g. "aircraft:3c6444", "drone:1581F4XY..." or "ble:9a3f02c1".

WiFi clients and BLE devices change their address all the time, so they are
keyed by `dev_sig`, the fingerprint of what they transmit. Two phones of the
same model can share it: marking one as known marks both.
"""


def entity_of(signal_type, channel, device_id, meta, freq_mhz=0):
    """(key, label) of the emitter, or (None, "") if it can't be told apart
    from others (voice, phone uplink, raw LoRa energy...)."""
    sig = signal_type or ""
    channel = channel or ""
    if sig in ("RemoteID", "RemoteID-operator"):
        drone = meta.get("drone_id") or (
            channel[:-3] if channel.endswith("-op") else channel)
        return _key("drone", drone), drone
    if sig == "DroneCtrl":
        protocol = meta.get("protocol") or meta.get("drone_type") or "?"
        return f"drone:ctrl:{protocol.lower()}", protocol
    if sig in ("DroneVideo", "FPV-Analog"):
        label = f"{freq_mhz:.3f} MHz"
        return f"drone:video:{freq_mhz:.3f}", label
    if sig in ("ADS-B", "adsb"):
        icao = meta.get("icao") or channel
        return _key("aircraft", icao), (meta.get("callsign") or "").strip() or icao
    if sig == "AIS":
        mmsi = str(meta.get("mmsi") or channel)
        return _key("vessel", mmsi), (meta.get("name") or "").strip() or mmsi
    if sig == "keyfob":
        code = meta.get("data_hex") or ""
        return _key("keyfob", code), code
    if sig == "tpms":
        sensor = meta.get("sensor_id") or next(iter(meta.get("sensor_ids") or []), "")
        return _key("tpms", sensor), sensor
    if sig == "WiFi-AP":
        bssid = meta.get("bssid") or device_id or ""
        return _key("ap", bssid), meta.get("ssid") or bssid
    if sig == "WiFi-Probe":
        dev_sig = meta.get("dev_sig") or ""
        return _key("wifi", dev_sig), meta.get("manufacturer") or dev_sig
    if sig == "BLE-Adv":
        dev_sig = meta.get("dev_sig") or ""
        return _key("ble", dev_sig), (
            meta.get("apple_device") or meta.get("name")
            or meta.get("manufacturer") or dev_sig)
    if sig.startswith("Meshtastic-"):
        node = meta.get("node_id") or device_id or ""
        return _key("mesh", node), meta.get("node_name") or node
    if sig.startswith("ISM:"):
        ident = str(channel or meta.get("code") or meta.get("encrypted") or "")
        kind = "tpms" if meta.get("type") == "TPMS" else "ism"
        return _key(kind, ident and f"{sig[4:]}:{ident}"), f"{sig[4:]} {ident}".strip()
    return None, ""


def _key(kind, ident):
    ident = str(ident or "").strip().lower()
    return f"{kind}:{ident}" if ident else None


# Kinds whose detections carry the emitter's own position. For the rest, the
# coordinates are where this receiver was when it heard them.
SELF_LOCATED = ("drone", "aircraft", "vessel", "mesh")


def kind_of(key):
    return key.split(":", 1)[0] if key else ""
