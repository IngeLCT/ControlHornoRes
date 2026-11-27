"""Registro de GDX-TC por BLE y PT100 filtrada de la Pico por Wi-Fi.

Ejecutar con Python 3.10 o posterior. Detener con Ctrl+C.
Dependencia: pip install -r requirements_registro.txt
"""

import argparse
import asyncio
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import threading
import time
from urllib.request import ProxyHandler, build_opener


PICO_URL = "http://192.168.1.81"
GDX_NOMBRE = "GDX-TC"  # Puede ser el nombre completo para elegir un equipo concreto.
GDX_CANAL = 1  # Termopar, en grados Celsius.
INTERVALO_S = 1.0


def numero(valor):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ValueError("Temperatura ausente o no numerica")
    if not math.isfinite(valor):
        raise ValueError("Temperatura no finita")
    return float(valor)


def leer_pico(url):
    # No enviar una direccion local al proxy configurado en Windows.
    with build_opener(ProxyHandler({})).open(
        url.rstrip("/") + "/api/status", timeout=0.8
    ) as respuesta:
        estado = json.load(respuesta)
    temperatura = estado["temperature"]
    if not temperatura.get("valid"):
        raise ValueError("La Pico informa temperatura invalida")
    edad = temperatura.get("age_ms")
    if edad is not None and not 0 <= edad <= 3500:
        raise ValueError("Temperatura de la Pico desactualizada")
    # Versiones 3/4/5: CVD filtrada. Firmware original: filtered_c.
    campo = "cvd_filtered_c" if "cvd_filtered_c" in temperatura else "filtered_c"
    if campo == "cvd_filtered_c" and not temperatura.get("cvd_valid", True):
        raise ValueError("La Pico informa temperatura CVD invalida")
    return numero(temperatura.get(campo))


class LecturaBLE(threading.Thread):
    """El BLE se lee aparte para que sus esperas no detengan las filas del CSV."""

    def __init__(self, detener, nombre, canal):
        super().__init__(name="GDX-TC", daemon=True)
        self.detener = detener
        self.nombre = nombre
        self.canal = canal
        self.lock = threading.Lock()
        self.valor = None
        self.instante = 0.0
        self.error = "Buscando GDX-TC"

    def publicar(self, valor=None, error=""):
        with self.lock:
            self.valor, self.error = valor, error
            self.instante = time.monotonic()

    def obtener(self):
        with self.lock:
            if self.error:
                return None, self.error
            if time.monotonic() - self.instante > 2.5:
                return None, "Sin lectura BLE reciente"
            return self.valor, ""

    def run(self):
        from godirect import GoDirect

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            while not self.detener.is_set():
                biblioteca = dispositivo = None
                try:
                    biblioteca = GoDirect(use_ble=True, use_usb=False)
                    equipos = [d for d in biblioteca.list_devices()
                               if self.nombre.upper() in d.name.upper()]
                    if len(equipos) != 1:
                        raise RuntimeError(
                            "No se encontro GDX-TC" if not equipos else
                            "Hay varios GDX-TC; especifica --gdx con su nombre completo")
                    dispositivo = equipos[0]
                    if not dispositivo.open():
                        raise RuntimeError("No se pudo abrir " + dispositivo.name)
                    dispositivo.enable_sensors([self.canal])
                    sensor = dispositivo.get_sensor(self.canal)
                    unidades = sensor.sensor_units.lower().replace("°", "").strip()
                    if unidades not in ("c", "degc", "celsius", "deg c"):
                        raise ValueError("El canal elegido no esta en Celsius: " + str(sensor))
                    if not dispositivo.start(period=1000):
                        raise RuntimeError("No se pudo iniciar el GDX-TC")
                    while not self.detener.is_set():
                        if not dispositivo.read(timeout=2000) or not sensor.values:
                            raise RuntimeError("Sin respuesta del GDX-TC")
                        self.publicar(numero(sensor.values[-1]))
                        sensor.clear()
                except Exception as exc:
                    self.publicar(error=str(exc))
                finally:
                    if dispositivo is not None:
                        for accion in (dispositivo.stop, dispositivo.close):
                            try:
                                accion()
                            except Exception:
                                pass
                    if biblioteca is not None:
                        biblioteca.quit()
                self.detener.wait(3)
        finally:
            loop.close()


def registrar(url, nombre, canal, duracion=None):
    detener = threading.Event()
    ble = LecturaBLE(detener, nombre, canal)
    archivo = Path(__file__).resolve().parent / (
        "temperaturas_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".csv")
    inicio = time.monotonic()
    siguiente = inicio
    print("CSV:", archivo, flush=True)
    print("Registro cada 1 s. Detener con Ctrl+C. Conectando sensores...", flush=True)
    try:
        with archivo.open("x", newline="", encoding="utf-8-sig") as salida:
            escritor = csv.writer(salida)
            escritor.writerow(["fecha_hora", "tiempo_s", "gdx_tc_c",
                               "pico_filtrada_c", "error_gdx", "error_pico"])
            salida.flush()
            ble.start()
            while duracion is None or time.monotonic() - inicio < duracion:
                if detener.wait(max(0, siguiente - time.monotonic())):
                    break
                if duracion is not None and time.monotonic() - inicio >= duracion:
                    break
                fecha = datetime.now().astimezone().isoformat(timespec="milliseconds")
                transcurrido = time.monotonic() - inicio
                pico, error_pico = None, ""
                try:
                    pico = leer_pico(url)
                except Exception as exc:
                    error_pico = str(exc)
                gdx, error_gdx = ble.obtener()
                formato = lambda valor: "" if valor is None else f"{valor:.4f}"
                escritor.writerow([fecha, f"{transcurrido:.3f}", formato(gdx),
                                   formato(pico), error_gdx, error_pico])
                salida.flush()  # Cada fila queda escrita aun si se cierra la consola.
                print(f"{fecha} | GDX-TC: {formato(gdx) or 'SIN DATO'} C | "
                      f"Pico filtrada: {formato(pico) or 'SIN DATO'} C"
                      + (f" | BLE: {error_gdx}" if error_gdx else "")
                      + (f" | Pico: {error_pico}" if error_pico else ""), flush=True)
                siguiente += INTERVALO_S
                # Si Windows o la red se retrasan, no generar filas en rafaga.
                if siguiente < time.monotonic():
                    siguiente += (math.floor((time.monotonic() - siguiente) / INTERVALO_S) + 1) * INTERVALO_S
    except KeyboardInterrupt:
        print("\nRegistro detenido.")
    finally:
        detener.set()
        if ble.is_alive():
            ble.join(timeout=8)
        print("CSV guardado:", archivo, flush=True)
    return archivo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pico", default=PICO_URL, help="URL de la Pico")
    parser.add_argument("--gdx", default=GDX_NOMBRE, help="Nombre BLE del GDX-TC")
    parser.add_argument("--canal", default=GDX_CANAL, type=int)
    parser.add_argument("--duracion", type=float, help="Segundos; por defecto hasta Ctrl+C")
    args = parser.parse_args()
    try:
        import godirect  # noqa: F401
    except ImportError:
        parser.exit(1, "Instala la dependencia: python -m pip install -r requirements_registro.txt\n")
    registrar(args.pico, args.gdx, args.canal, args.duracion)


if __name__ == "__main__":
    main()
