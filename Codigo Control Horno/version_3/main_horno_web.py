"""Horno: Burst Fire GP9, PT100 GP27 y SensorWatts con servidor Web local.

Inicio siempre en STOP. GP10 sin cambios. No contiene PID.
"""
import asyncio
import network
from time import ticks_ms, ticks_add, ticks_diff
from config_horno import crear_controlador, CICLOS_RESISTENCIAS, PT100_PIN
from config_web import (SSID, CLAVE, IP_SENSORWATTS, WEB_PORT, SENSORWATTS_PORT,
                        SENSORWATTS_PATH, SENSORWATTS_PERIOD_MS, SENSORWATTS_TIMEOUT_MS,
                        SENSORWATTS_STALE_MS, SENSORWATTS_FIELDS,
                        WEB_REQUEST_TIMEOUT_MS, WEB_MAX_CLIENTS)
from pt100 import PT100Reader, PERIODO_MS
from sensorwatts import fetch_sensorwatts, extract_sensorwatts
from web_horno import HornoState, HornoWebServer


async def temperature_task(state, sensor):
    siguiente = ticks_ms()
    while True:
        reading = sensor.read()
        state.update_temperature(reading)
        if reading["valid"]:
            print("PT100: raw={:.1f} T={:.1f} C Tf={:.1f} C".format(
                reading["raw"], reading["temperature_c"], reading["filtered_c"]))
        else:
            print("PT100: ADC en limite; temperatura no disponible")
        siguiente = ticks_add(siguiente, PERIODO_MS)
        espera = ticks_diff(siguiente, ticks_ms())
        if espera <= 0:
            siguiente = ticks_ms()
        await asyncio.sleep(max(0, espera) / 1000)


async def sensorwatts_task(state):
    while True:
        inicio = ticks_ms()
        if state.wifi_connected:
            try:
                payload = await fetch_sensorwatts(IP_SENSORWATTS, SENSORWATTS_PORT,
                                                  SENSORWATTS_PATH, SENSORWATTS_TIMEOUT_MS)
                values = extract_sensorwatts(payload, SENSORWATTS_FIELDS)
                state.update_sensorwatts(values)
            except (OSError, ValueError, asyncio.TimeoutError) as error:
                state.sensorwatts_failed("SensorWatts sin lectura: " + str(error))
        else:
            state.sensorwatts_failed("Wi-Fi desconectado")
        elapsed = ticks_diff(ticks_ms(), inicio)
        await asyncio.sleep(max(50, SENSORWATTS_PERIOD_MS - elapsed) / 1000)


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


async def diagnostics_task(state):
    while True:
        s = state.snapshot()
        c = s["control"]
        print("Burst: {}/60 solicitado, {}/60 programado | {} | sync={} | rechazo={} perdida={} tiempo={}".format(
            c["requested_cycles"], c["programmed_cycles"],
            "ENABLED" if c["enabled"] else c["fault"], c["synchronized"],
            c["rejected_edges"], c["sync_losses"], c["timing_errors"]))
        sw = s["sensorwatts"]
        if sw["valid"]:
            print("SensorWatts: {:.2f} V | {:.2f} A | {:.2f} W".format(
                sw["voltage_v"], sw["current_a"], sw["power_w"]))
        else:
            print("SensorWatts:", sw["error"] or "Lectura no actualizada")
        await asyncio.sleep(1)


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
                 asyncio.create_task(diagnostics_task(state))]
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


def main():
    print("Horno Web: GP8 Zout, GP9 resistencias, GP27 PT100. GP10 sin cambios.")
    try:
        asyncio.run(run_horno_web())
    except KeyboardInterrupt:
        print("Servidor detenido, GP9 LOW.")
    finally:
        asyncio.new_event_loop()


if __name__ == "__main__":
    main()
