# SDRTAK

[English](README.md) · **Español**

ATAK + SDR para detectar señales de radio, localizarlas y verlas en un mapa en directo.

> SDRTAK es una versión de [arall/sigint](https://github.com/arall/sigint), creado por Gerard Arall, que escribió el sistema en el que se basa. Los cambios de esta versión están en [CHANGES.md](CHANGES.md) (en inglés).

![Mapa de la demostración, con un dron desconocido dentro de la zona de aviso](docs/images/demo-es.png)

Con uno o varios receptores SDR, detecta walkie-talkies, aeronaves, barcos, drones, mandos, sensores de neumáticos, móviles, WiFi, Bluetooth y más. Guarda cada detección, la enseña en un panel web y la envía a ATAK. Varios nodos repartidos y unidos por una malla Meshtastic pueden localizar a un emisor entre todos.

## Pruébalo sin antena

```sh
python3 -m venv venv && source venv/bin/activate
# En Windows: python -m venv venv y después venv\Scripts\activate
pip install -r requirements.txt
python src/sdr.py demo
```

Abre <http://localhost:8080>. Las señales son inventadas y llevan la marca DEMO.

## Con un receptor

```sh
python src/sdr.py pmr          # escuchar walkie-talkies PMR446
python src/sdr.py web          # el panel, en otra terminal
```

Los controladores y programas que hacen falta están en **[docs/install.md](docs/install.md)** (en inglés).

## Qué ofrece

- Panel en español e inglés, también desde el móvil.
- Avisos con reglas y zonas, en el panel y en ATAK / WinTAK.
- Lista de tus propios dispositivos, para que solo destaque lo demás.
- Exportación a CSV, KML e informe PDF.

**[docs/guia.md](docs/guia.md)** explica cómo usarlo todo. El panel no tiene contraseña: úsalo solo en una red de confianza.

## Documentación

La [guía de uso](docs/guia.md) está en español. El resto, en [docs/](docs/), en inglés.

## Licencia

Apache 2.0: consulta [LICENSE](LICENSE).
