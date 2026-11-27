"""Crea los componentes del horno, ejecuta sus tareas y libera los recursos.

Inicio siempre en STOP. GP10 sin cambios. PID de temperatura opcional.
"""
import asyncio
import network
from time import ticks_ms, ticks_add, ticks_diff
from config import (crear_controlador, CICLOS_RESISTENCIAS, PT100_PIN,
                    SSID, CLAVE, WEB_PORT, HOST_TIMEOUT_MS,
                    WEB_REQUEST_TIMEOUT_MS, WEB_MAX_CLIENTS)
from pt100 import PT100Reader, temperature_task
from web_horno import HornoState, HornoWebServer


def disable_wifi_power_save(wlan, state):
    """Aplicar despues de connect() y repetir al establecer/reestablecer el enlace."""
    try:
        wlan.config(pm=0xa11140)
        state.wifi_pm = "0xa11140"
    except (AttributeError, ValueError, OSError) as error:
        state.wifi_pm = "error: " + str(error)
        print("No se pudo desactivar ahorro Wi-Fi:", error)


async def wifi_task(state, wlan):
    proximo = ticks_ms()
    conectado_antes = False
    ip_anterior = ""
    while True:
        conectado = wlan.isconnected()
        state.wifi_connected = conectado
        if conectado:
            if not conectado_antes:
                disable_wifi_power_save(wlan, state)
                if state.wifi_seen:
                    state.wifi_reconnects += 1
                state.wifi_seen = True
            try:
                state.wifi_rssi = wlan.status("rssi")
            except (AttributeError, ValueError, OSError):
                state.wifi_rssi = None
            state.ip = wlan.ifconfig()[0]
            if state.ip != ip_anterior:
                print("API lista: http://{}:{}/api/status".format(state.ip, WEB_PORT))
                print("Inicio en STOP. Controlar desde la app NiceGUI.")
                ip_anterior = state.ip
        else:
            state.ip = ""
            if conectado_antes:
                state.stop()
                state.wifi_rssi = None
                print("Wi-Fi perdido: GP9 detenido. Reconectar no reactiva la salida.")
                ip_anterior = ""
            now = ticks_ms()
            if ticks_diff(now, proximo) >= 0:
                try:
                    wlan.connect(SSID, CLAVE)
                    disable_wifi_power_save(wlan, state)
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
        state = HornoState(controller, stale_ms=HOST_TIMEOUT_MS)
        sensor = PT100Reader(PT100_PIN)
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
        app = HornoWebServer(state, WEB_REQUEST_TIMEOUT_MS, WEB_MAX_CLIENTS)
        server = await asyncio.start_server(app.client, "0.0.0.0", WEB_PORT, backlog=4)
        tasks = [asyncio.create_task(temperature_task(state, sensor)),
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
        state.supervise()
        state.pid.tick()
        await asyncio.sleep(0.1)


def main():
    print("Horno V6 API: GP8 Zout, GP9 resistencias, GP27 PT100. GP10 sin cambios.")
    try:
        asyncio.run(run_horno_web())
    except KeyboardInterrupt:
        print("Servidor detenido, GP9 LOW.")
    finally:
        asyncio.new_event_loop()
