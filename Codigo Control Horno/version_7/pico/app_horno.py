"""Crea los componentes del horno, ejecuta sus tareas y libera los recursos.

Inicio siempre en STOP. GP10 sin cambios. PID de temperatura opcional.
"""
import asyncio
import network
import wire
from tcp_server import Server
from time import ticks_ms, ticks_add, ticks_diff
from config import (crear_controlador, CICLOS_RESISTENCIAS, PT100_PIN,
                    SSID, CLAVE)
from pt100 import PT100Reader, temperature_task
from web_horno import HornoState


def disable_wifi_power_save(wlan, state):
    """Aplicar despues de connect() y repetir al establecer/reestablecer el enlace."""
    try:
        wlan.config(pm=getattr(network.WLAN, "PM_NONE", 0xa11140))
        state.wifi_pm = "PM_NONE"
    except (AttributeError, ValueError, OSError) as error:
        state.wifi_pm = "error: " + str(error)
        print("No se pudo desactivar ahorro Wi-Fi:", error)


async def wifi_task(state, wlan, app):
    proximo = ticks_ms()
    attempt = 0
    conectado_antes = False
    ip_anterior = ""
    while True:
        conectado = wlan.isconnected()
        state.wifi_connected = conectado
        if conectado:
            attempt = 0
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
                print("TCP listo: {}:{}".format(state.ip, wire.PORT))
                print("Inicio en STOP. Controlar desde la app NiceGUI.")
                ip_anterior = state.ip
        else:
            state.ip = ""
            if conectado_antes:
                proximo = ticks_ms()
                app.session = ""
                app.safe("Wi-Fi perdido")
                state.wifi_rssi = None
                print("Wi-Fi perdido: GP9 detenido. Reconectar no reactiva la salida.")
                ip_anterior = ""
            now = ticks_ms()
            if ticks_diff(now, proximo) >= 0:
                try:
                    if attempt == len(wire.BACKOFF)-1 or wlan.status() != getattr(network, "STAT_CONNECTING", 1):
                        wlan.connect(SSID, CLAVE)
                    disable_wifi_power_save(wlan, state)
                    print("Conectando Wi-Fi...")
                except OSError as error:
                    print("Wi-Fi:", error)
                proximo = ticks_add(now, int(wire.BACKOFF[attempt] * 1000))
                attempt = min(attempt + 1, len(wire.BACKOFF)-1)
        conectado_antes = conectado
        await asyncio.sleep(.25 if not conectado else .5)


async def run_horno_web():
    controller = crear_controlador()
    server = stop_server = None
    tasks = []
    try:
        controller.set_cycles(CICLOS_RESISTENCIAS)
        state = HornoState(controller, stale_ms=wire.SAFE_MS)
        sensor = PT100Reader(PT100_PIN)
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
        app = Server(state)
        server = await asyncio.start_server(app.client, "0.0.0.0", wire.PORT, backlog=1)
        stop_server = await asyncio.start_server(app.stop_client, "0.0.0.0", wire.STOP_PORT, backlog=1)
        tasks = [asyncio.create_task(temperature_task(state, sensor)),
                 asyncio.create_task(wifi_task(state, wlan, app)),
                 asyncio.create_task(control_test_task(state, app))]
        await asyncio.gather(*tasks)
    finally:
        controller.stop()
        try:
            for task in tasks:
                task.cancel()
            if stop_server is not None:
                stop_server.close()
                await stop_server.wait_closed()
            if server is not None:
                server.close()
                await server.wait_closed()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            controller.close()


async def control_test_task(state, app):
    while True:
        app.supervise()
        state.supervise()
        state.pid.tick()
        await asyncio.sleep(0.1)


def main():
    print("Horno V7 TCP: GP8 Zout, GP9 resistencias, GP27 PT100. GP10 sin cambios.")
    try:
        asyncio.run(run_horno_web())
    except KeyboardInterrupt:
        print("Servidor detenido, GP9 LOW.")
    finally:
        asyncio.new_event_loop()
