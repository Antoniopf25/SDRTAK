# Guía de uso

[English](guide.md) · **Español**

Cómo usar SDRTAK en el día a día. La instalación está en [install.md](install.md) y todos los comandos de radio en [scanners.md](scanners.md), ambos en inglés.

Las opciones como `--tak`, `--gps` u `--output` van **antes** del comando: `sdr.py --tak --gps adsb`.

## Demostración

```sh
python src/sdr.py demo                                  # escena inventada en el puerto de Valencia
python src/sdr.py demo --lat 40.4 --lon -3.7 --speed 4  # en otro sitio y cuatro veces más rápido
python src/sdr.py demo --db grabaciones/detections.db   # repetir algo que grabaste
python src/sdr.py --tak demo                            # también en ATAK, con la marca [DEMO]
```

En la escena inventada aparece un dron desconocido a los 15 segundos y entra en la zona de aviso al minuto y medio, más o menos. Después salen un dron conocido, interferencias, ataques WiFi y una aeronave en emergencia; se repite cada 15 minutos.

La demostración escribe en `output/demo` y lo vacía al empezar. Tus grabaciones no se tocan. Con `--tak`, los marcadores los ve todo el que esté conectado a ese servidor TAK.

## Panel

```sh
python src/sdr.py web                                        # lo ya grabado, o un escáner que tengas en marcha aparte
sudo venv/bin/python src/sdr.py server configs/server.json --web   # todo a la vez
```

Abre <http://localhost:8080>. El botón **ES / EN** cambia el idioma y el navegador lo recuerda.

**Desde el móvil:** conéctalo a la misma WiFi y abre la dirección «Phone or tablet» que sale en la terminal. Si en Windows no carga, permite Python en el cortafuegos para redes privadas.

> El panel no tiene contraseña. Cualquiera que esté en esa red puede verlo y cambiar sus ajustes. No abras su puerto a internet.

Arriba se elige la **sesión** (en directo o una anterior) y la **antigüedad** de lo que se muestra. Las dos se aplican a Señales, Mapa y exportaciones.

## Dispositivos conocidos

Pulsa ☆ junto a una aeronave, barco, dron, red, móvil, mando o sensor de rueda y ponle un nombre. Desde entonces:

- sale con tu nombre y una ★;
- nunca provoca un aviso;
- **Ocultar conocidos** lo quita de Señales, Dispositivos y Mapa.

Lo que se oye por primera vez en los últimos 10 minutos lleva la marca **NUEVO**. La pestaña **Conocidos** los reúne todos; pulsa ★ para cambiar un nombre, o déjalo vacío para quitarlo.

Los móviles cambian de dirección continuamente, así que se reconocen por una huella que pueden compartir los del mismo modelo. Al marcar el tuyo puedes estar marcando también otro igual.

## Avisos

La pestaña **Avisos** tiene el historial, las reglas y las zonas. Al principio solo están activas las dos de drones.

| Regla | Cuándo | Al principio |
|---|---|---|
| Dron desconocido | Un dron se identifica (RemoteID) y no está en tu lista | activa |
| Dron desconocido dentro de una zona | Entra en una zona | activa |
| Posible mando o vídeo de dron | Una señal parecida a la de un dron. Se equivoca a menudo | apagada |
| Vuelve un dispositivo | Un móvil, coche o mando regresa tras faltar un rato | apagada |
| Interferencias y ataques WiFi | Posibles interferencias, ataques de desconexión y redes suplantadas | apagada |
| Aeronave en emergencia | Squawk 7500, 7600, 7700 o código de emergencia | apagada |

Solo se puede distinguir y situar en el mapa a los drones que emiten RemoteID. Los caseros o modificados pueden no hacerlo.

**Zonas.** La primera son 2 km alrededor del sensor. Tiene que saber dónde está: usa `--gps` o arrastra el sensor a su sitio en el mapa. **Añadir zona** pone otra donde esté mirando el mapa.

**Sonido.** El navegador lo permite después de tocar la página una vez. Los avisos saltan mientras esté en marcha `web`, `server` o `demo`.

**ATAK / WinTAK.** Con `--tak`, cada aviso llega también como mensaje de chat y marcador de emergencia:

```sh
python src/sdr.py --tak web
sudo venv/bin/python src/sdr.py --tak server configs/server.json --web
```

Para conectarlo a tu servidor, mira [tak.md](tak.md) (en inglés).

## Exportar

El botón **Exportar** guarda lo que hayas elegido arriba (sesión, antigüedad, ocultar conocidos) y la categoría que marques:

- **CSV**: todas las detecciones, para Excel o LibreOffice. En español usa `;` y coma decimal.
- **KML**: recorridos, últimas posiciones, avisos y zonas, para Google Earth, ATAK o WinTAK.
- **PDF**: informe con resumen, actividad, mapa, avisos y listas.

Desde la terminal:

```sh
python src/sdr.py export pdf --hours 24
python src/sdr.py export csv --cat drones,aircraft -f drones.csv
python src/sdr.py --output output/demo export kml       # de la demostración
```

## Archivos

Todo está en `output/`: `detections.db` (detecciones y avisos), `known_devices.json` (conocidos) y `alert_rules.json` (reglas y zonas). `--wipe` borra las grabaciones y conserva esas dos listas.

Los avisos enviados a TAK, la demostración y las exportaciones desde la terminal salen en español. Para tenerlos en inglés, pon `SDRTAK_LANG=en` en `.env`.
