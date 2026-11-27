"""Crea los componentes del horno, ejecuta sus tareas y libera los recursos.

Inicio siempre en STOP. GP10 sin cambios. PID de temperatura opcional.
"""
import asyncio
import network
from time import ticks_ms, ticks_add, ticks_diff
from config import (crear_controlador, CICLOS_RESISTENCIAS, PT100_PIN,
                    SSID, CLAVE, WEB_PORT, SENSORWATTS_STALE_MS,
                    WEB_REQUEST_TIMEOUT_MS, WEB_MAX_CLIENTS)
from pt100 import PT100Reader, temperature_task
from sensorwatts import sensorwatts_task
from web_horno import HornoState, HornoWebServer


async def wifi_task(state, wlan):
    proximo = ticks_ms()
    conectado_antes = False
    ip_anterior = ""
    while True:
        conectado = wlan.isconnected()
        state.wifi_connected = conectado
        if conectado:
            state.ip = wlan.ifconfig()[0]
            if state.ip != ip_anterior:
                print("Servidor Web listo: http://{}:{}/".format(state.ip, WEB_PORT))
                print("Inicio en STOP. Seleccionar ciclos y pulsar Iniciar en la pagina.")
                ip_anterior = state.ip
        else:
            state.ip = ""
            if conectado_antes:
                state.stop()
                state.sensorwatts_failed("Wi-Fi desconectado")
                print("Wi-Fi perdido: GP9 detenido. Reconectar no reactiva la salida.")
                ip_anterior = ""
            now = ticks_ms()
            if ticks_diff(now, proximo) >= 0:
                try:
                    wlan.connect(SSID, CLAVE)
                    print("Conectando Wi-Fi...")
                except OSError as error:
                    print("Wi-Fi:", error)
                proximo = ticks_add(now, 15000)
        conectado_antes = conectado
        await asyncio.sleep(0.5)


async def run_horno_web():
    controller = crear_controlador()
    server = None
    tasks = []
    try:
        controller.set_cycles(CICLOS_RESISTENCIAS)
        state = HornoState(controller, stale_ms=SENSORWATTS_STALE_MS)
        sensor = PT100Reader(PT100_PIN)
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
        try:
            wlan.config(pm=wlan.PM_NONE)
        except (AttributeError, ValueError):
            print("Wi-Fi: firmware sin ajuste PM_NONE; usando configuracion disponible.")
        app = HornoWebServer(state, WEB_REQUEST_TIMEOUT_MS, WEB_MAX_CLIENTS)
        server = await asyncio.start_server(app.client, "0.0.0.0", WEB_PORT, backlog=4)
        tasks = [asyncio.create_task(temperature_task(state, sensor)),
                 asyncio.create_task(sensorwatts_task(state)),
                 asyncio.create_task(wifi_task(state, wlan)),
                 asyncio.create_task(control_test_task(state))]
        await asyncio.gather(*tasks)
    finally:
        controller.stop()
        try:
            for task in tasks:
                task.cancel()
            if server is not None:
                server.close()
                await server.wait_closed()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            controller.close()


async def control_test_task(state):
    while True:
        state.control_test.tick()
        state.pid.tick()
        await asyncio.sleep(0.1)


def main():
    print("Horno Web: GP8 Zout, GP9 resistencias, GP27 PT100. GP10 sin cambios.")
    try:
        asyncio.run(run_horno_web())
    except KeyboardInterrupt:
        print("Servidor detenido, GP9 LOW.")
    finally:
        asyncio.new_event_loop()
