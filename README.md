# SDRTAK

**English** · [Español](README.es.md)

ATAK + SDR for signal detection, triangulation, and real-time situational awareness.

> SDRTAK is a fork of [arall/sigint](https://github.com/arall/sigint), created by Gerard Arall, who wrote the system this is built on. What this version changes is listed in [CHANGES.md](CHANGES.md).

![Map of the demo, with an unknown drone inside the alert zone](docs/images/demo.png)

A distributed SIGINT system. A central server scans bands continuously with wideband SDRs and coordinates remote sensor nodes over a Meshtastic mesh. Short-burst signals (keyfobs, TPMS, pagers) are scanned autonomously and triangulated post-hoc; longer transmissions (PMR voice, cellular uplinks) are tasked to nodes on demand. Detections flow into SQLite, surface on a live web dashboard, and stream as CoT events to ATAK for map overlay.

## Try it without an antenna

```sh
python3 -m venv venv && source venv/bin/activate
# Windows: python -m venv venv, then venv\Scripts\activate
pip install -r requirements.txt
python src/sdr.py demo
```

Open <http://localhost:8080>. The signals are invented and marked DEMO.

## With a radio

```sh
python src/sdr.py pmr          # listen to PMR446 walkie-talkies
python src/sdr.py web          # dashboard, in another terminal
```

See **[docs/install.md](docs/install.md)** for system dependencies, SDR drivers, and service-mode setup.

## What you get

- Dashboard in English and Spanish, also on the phone.
- Alerts with rules and zones, on the dashboard and in ATAK / WinTAK.
- A list of your own devices, so that only the rest stands out.
- Exports to CSV, KML and a PDF report.

**[docs/guide.md](docs/guide.md)** explains how to use all of it. The dashboard has no password: run it only on a network you trust.

## Documentation

Full documentation lives in **[docs/](docs/)**.

## License

Licensed under the Apache License 2.0 — see **[LICENSE](LICENSE)**.
