"""GET /readings de SensorWatts por asyncio; medidas reales, sin P=V*I."""
import asyncio
import json
import time
import sys
import socket
import select
import errno
from config import (IP_SENSORWATTS, SENSORWATTS_PORT, SENSORWATTS_PATH,
                    SENSORWATTS_PERIOD_MS, SENSORWATTS_TIMEOUT_MS, SENSORWATTS_FIELDS)
from http_pico import read_head, read_body, close_stream, HTTPError

_MICROPYTHON = sys.implementation.name == "micropython"


async def _open_sensorwatts(host, port):
    if not _MICROPYTHON:
        return await asyncio.open_connection(host, port)
    # Conservar el socket desde antes del handshake. En MicroPython 1.29,
    # open_connection puede cancelarse antes de devolver el Stream y dejar
    # el socket pendiente hasta el GC, agotando los recursos TCP de lwIP.
    address = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)[0]
    connection = socket.socket(address[0], address[1], address[2])
    try:
        connection.setblocking(False)
        try:
            connection.connect(address[-1])
        except OSError as error:
            pending = (errno.EINPROGRESS, getattr(errno, "EALREADY", 114),
                       getattr(errno, "EWOULDBLOCK", 11))
            if not error.args or error.args[0] not in pending:
                raise
        poller = select.poll()
        poller.register(connection, select.POLLOUT)
        try:
            while True:
                events = poller.poll(0)
                if events:
                    flags = events[0][1]
                    if flags & (select.POLLERR | select.POLLHUP):
                        raise OSError(errno.ECONNABORTED, "Conexion SensorWatts fallida")
                    if flags & select.POLLOUT:
                        break
                await asyncio.sleep(0.02)
        finally:
            poller.unregister(connection)
        # En MicroPython StreamReader y StreamWriter son la misma clase Stream.
        stream = asyncio.StreamReader(connection)
        return stream, stream
    except BaseException:
        connection.close()
        raise


def extract_sensorwatts(payload, fields=None):
    if not isinstance(payload, dict):
        raise ValueError("SensorWatts no devolvio un objeto JSON")
    if fields is None:
        fields = {"voltage_v": "voltaje", "current_a": "corriente", "power_w": "potencia"}
    fields = dict(fields)
    fields["time_s"] = "Tiempo"
    result = {}
    for target, source in fields.items():
        raw = payload.get(source)
        if raw is None or isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
            raise ValueError("Medida SensorWatts ausente o invalida: " + source)
        try:
            value = float(raw)
        except (ValueError, TypeError):
            raise ValueError("Medida SensorWatts no numerica: " + source)
        if value != value or abs(value) > 1e12:
            raise ValueError("Medida SensorWatts no finita: " + source)
        if target == "time_s" and (value < 0 or value != int(value)):
            raise ValueError("Tiempo SensorWatts debe ser un entero no negativo")
        result[target] = int(value) if target == "time_s" else value
    return result


async def _fetch_sensorwatts(host, port, path):
    writer = None
    try:
        reader, writer = await _open_sensorwatts(host, port)
        request = ("GET {} HTTP/1.1\r\nHost: {}:{}\r\nAccept: application/json\r\n"
                   "Accept-Encoding: identity\r\nConnection: close\r\n\r\n").format(path, host, port)
        writer.write(request.encode("utf-8"))
        await writer.drain()
        first, headers, initial = await read_head(reader)
        parts = first.split(" ", 2)
        if len(parts) < 2 or parts[1] != "200":
            raise ValueError("SensorWatts HTTP " + (parts[1] if len(parts) > 1 else "invalido"))
        if headers.get("content-encoding", "identity").lower() != "identity":
            raise ValueError("SensorWatts envio contenido comprimido")
        body = await read_body(reader, headers, initial, limit=16384)
        return json.loads(body.decode("utf-8"))
    finally:
        await close_stream(writer)


async def fetch_sensorwatts(host, port=80, path="/readings", timeout_ms=1500):
    try:
        return await asyncio.wait_for(_fetch_sensorwatts(host, port, path), timeout_ms / 1000)
    except HTTPError as error:
        raise ValueError("SensorWatts: " + error.message)


async def sensorwatts_task(state):
    failures = 0
    while True:
        inicio = time.ticks_ms()
        if state.wifi_connected:
            try:
                payload = await fetch_sensorwatts(IP_SENSORWATTS, SENSORWATTS_PORT,
                                                  SENSORWATTS_PATH, SENSORWATTS_TIMEOUT_MS)
                values = extract_sensorwatts(payload, SENSORWATTS_FIELDS)
                state.update_sensorwatts(values)
                failures = 0
            except (OSError, ValueError, asyncio.TimeoutError) as error:
                failures = min(3, failures + 1)
                state.sensorwatts_failed("SensorWatts sin lectura: " + (str(error) or type(error).__name__))
        else:
            failures = 0
            state.sensorwatts_failed("Wi-Fi desconectado")
        elapsed = time.ticks_diff(time.ticks_ms(), inicio)
        retry_period = SENSORWATTS_PERIOD_MS * (1 << failures)
        await asyncio.sleep(max(50, retry_period - elapsed) / 1000)
