# User guide

**English** · [Español](guia.md)

How to use SDRTAK day to day. For installation see [install.md](install.md); for every radio command, [scanners.md](scanners.md).

Options such as `--tak`, `--gps` or `--output` go **before** the command: `sdr.py --tak --gps adsb`.

## Demo

```sh
python src/sdr.py demo                                  # invented scene at Valencia harbour
python src/sdr.py demo --lat 40.4 --lon -3.7 --speed 4  # somewhere else, four times faster
python src/sdr.py demo --db recordings/detections.db    # replay something you recorded
python src/sdr.py --tak demo                            # also on ATAK, marked [DEMO]
```

In the invented scene an unknown drone appears after 15 seconds and enters the alert zone at about a minute and a half. Later come a known drone, interference, WiFi attacks and an aircraft in emergency; it repeats every 15 minutes.

The demo writes to `output/demo` and empties it on every start. Your recordings are not touched. With `--tak`, everyone connected to that TAK server sees the markers.

## Dashboard

```sh
python src/sdr.py web                                        # what is already recorded, or a scanner running apart
sudo venv/bin/python src/sdr.py server configs/server.json --web   # everything at once
```

Open <http://localhost:8080>. The **ES / EN** button changes the language; the browser remembers it.

**On the phone:** connect it to the same WiFi and open the "Phone or tablet" address printed in the terminal. If it doesn't load on Windows, allow Python through the firewall on private networks.

> The dashboard has no password. Anyone on that network can see it and change its settings. Don't open its port to the internet.

At the top you choose the **session** (live or an earlier one) and the **age** of what is shown. Both apply to Signals, Map and exports.

## Known devices

Press ☆ next to an aircraft, vessel, drone, network, phone, keyfob or tyre sensor and give it a name. From then on:

- it shows your name with a ★;
- it never raises an alert;
- **Hide known** removes it from Signals, Devices and Map.

Anything first heard in the last 10 minutes carries a **NEW** badge. The **Known** tab lists them all; press ★ to rename one, or leave the name empty to remove it.

Phones change address all the time, so they are recognised by a fingerprint that phones of the same model may share. Marking yours can also cover someone else's identical phone.

## Alerts

The **Alerts** tab has the history, the rules and the zones. Only the two drone rules are on at first.

| Rule | When | At first |
|---|---|---|
| Unknown drone | A drone identifies itself (RemoteID) and is not on your list | on |
| Unknown drone inside a zone | It enters a zone | on |
| Possible drone control or video link | A signal that looks like a drone's. Often wrong | off |
| A device is back | A phone, car or keyfob returns after being away | off |
| Interference and WiFi attacks | Possible jamming, disconnection attacks, fake networks | off |
| Aircraft in emergency | Squawk 7500, 7600, 7700 or an emergency code | off |

Only drones that broadcast RemoteID can be told apart and placed on the map. Home-made or modified ones may not do it.

**Zones.** The first one is 2 km around the sensor. It needs to know where the sensor is: use `--gps`, or drag the sensor to its place on the map. **Add zone** puts another one where the map is looking.

**Sound.** The browser allows it after you touch the page once. Alerts are raised while `web`, `server` or `demo` is running.

**ATAK / WinTAK.** With `--tak`, each alert also arrives as a chat message and an emergency marker:

```sh
python src/sdr.py --tak web
sudo venv/bin/python src/sdr.py --tak server configs/server.json --web
```

To connect to your server see [tak.md](tak.md).

## Exports

The **Export** button saves what you have chosen above (session, age, hide known) and the category you pick:

- **CSV**: every detection, for Excel or LibreOffice. In Spanish it uses `;` and decimal commas.
- **KML**: tracks, last positions, alerts and zones, for Google Earth, ATAK or WinTAK.
- **PDF**: report with summary, activity, map, alerts and lists.

From the terminal:

```sh
python src/sdr.py export pdf --hours 24 --lang en
python src/sdr.py export csv --cat drones,aircraft -f drones.csv
python src/sdr.py --output output/demo export kml       # from the demo
```

## Files

Everything is in `output/`: `detections.db` (detections and alerts), `known_devices.json` and `alert_rules.json`. `--wipe` deletes the recordings and keeps those two lists.

Set `SDRTAK_LANG=en` in `.env` so that alerts sent to TAK, the demo and exports from the terminal are in English. Without it they are in Spanish.
