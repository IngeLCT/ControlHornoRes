"""Estado y servidor del horno. Compatible con CPython para pruebas locales."""
import asyncio
import binascii
import json
import os
try:
    from time import ticks_ms, ticks_diff
except ImportError:
    import time
    def ticks_ms():
        return int(time.monotonic() * 1000) & 0x3fffffff
    def ticks_diff(a, b):
        return ((a - b + 0x20000000) & 0x3fffffff) - 0x20000000
from http_pico import HTTPError, read_head, read_body, send_response, close_stream
from web_ui import PAGE


class HornoState:
    def __init__(self, controller, stale_ms=3500, clock=None, preview=False):
        self.controller = controller
        self.clock = clock or ticks_ms
        self.stale_ms = stale_ms
        self.preview = preview
        self.boot_id = binascii.hexlify(os.urandom(8)).decode()
        self.revision = 0
        initial = controller.get_status()
        self._signature = (initial["enabled"], initial["fault"])
        self.temperature = None
        self.temperature_at = None
        self.sensorwatts = None
        self.sensorwatts_at = None
        self.measurement_id = 0
        self.measurement_temperature = None
        self.measurement_temperature_at = None
        self.sensorwatts_error = "Esperando primera lectura"
        self.wifi_connected = False
        self.ip = ""

    def _observe(self):
        status = self.controller.get_status()
        signature = (status["enabled"], status["fault"])
        if signature != self._signature:
            self.revision = (self.revision + 1) & 0x0fffffff
            self._signature = signature
        return status

    def _changed(self):
        self.revision = (self.revision + 1) & 0x0fffffff
        status = self.controller.get_status()
        self._signature = (status["enabled"], status["fault"])

    def update_temperature(self, reading):
        self.temperature = reading
        self.temperature_at = self.clock()

    def update_sensorwatts(self, reading):
        if self.sensorwatts is None or self.sensorwatts["time_s"] != reading["time_s"]:
            self.measurement_id += 1
            self.measurement_temperature = dict(self.temperature) if self.temperature is not None else None
            self.measurement_temperature_at = self.temperature_at
            self.sensorwatts = dict(reading)
        self.sensorwatts_at = self.clock()
        self.sensorwatts_error = None

    def sensorwatts_failed(self, error):
        self.sensorwatts_error = str(error)

    def stop(self):
        self.controller.stop()
        self._changed()

    def snapshot(self):
        control = self._observe()
        now = self.clock()
        programmed = control["active_cycles"] if control["enabled"] else 0
        control["programmed_cycles"] = programmed
        control["on_ms"] = programmed * 1000.0 / 60
        control["off_ms"] = (60 - programmed) * 1000.0 / 60
        control["active_half_cycles"] = programmed * 2
        control["inactive_half_cycles"] = (60 - programmed) * 2
        temp_age = ticks_diff(now, self.measurement_temperature_at) if self.measurement_temperature_at is not None else None
        temperature = self.measurement_temperature
        temp_fresh = (temperature is not None and temp_age is not None
                      and 0 <= temp_age <= 3500)
        temp_valid = temp_fresh and temperature["valid"]
        cvd_valid = temp_valid and temperature.get("cvd_valid", False)
        sw_age = ticks_diff(now, self.sensorwatts_at) if self.sensorwatts_at is not None else None
        sw_valid = (self.sensorwatts is not None and self.sensorwatts_error is None
                    and sw_age is not None and 0 <= sw_age <= self.stale_ms)
        return {
            "ok": True, "session": self.boot_id, "control_revision": self.revision,
            "preview": self.preview, "control": control, "measurement_id": self.measurement_id,
            "network": {"connected": self.wifi_connected, "ip": self.ip},
            "temperature": {"valid": bool(temp_valid), "age_ms": temp_age,
                            "raw": temperature.get("raw") if temp_fresh else None,
                            "filtered_c": temperature["filtered_c"] if temp_valid else None,
                            "temperature_c": temperature.get("temperature_c") if temp_valid else None,
                            "cvd_valid": bool(cvd_valid),
                            "cvd_temperature_c": temperature.get("cvd_temperature_c") if cvd_valid else None,
                            "cvd_filtered_c": temperature.get("cvd_filtered_c") if cvd_valid else None},
            "sensorwatts": {"valid": bool(sw_valid), "age_ms": sw_age,
                            "error": self.sensorwatts_error,
                            "time_s": self.sensorwatts["time_s"] if sw_valid else None,
                            "voltage_v": self.sensorwatts["voltage_v"] if sw_valid else None,
                            "current_a": self.sensorwatts["current_a"] if sw_valid else None,
                            "power_w": self.sensorwatts["power_w"] if sw_valid else None},
        }

    def command(self, action, payload):
        status = self._observe()
        if not isinstance(payload, dict):
            raise HTTPError(400, "Se esperaba un objeto JSON")
        if action == "stop":
            # Las peticiones de apagado siempre tienen prioridad, incluso antiguas.
            self.stop()
            return self.snapshot()
        if action == "cycles":
            cycles = payload.get("cycles")
            if type(cycles) is not int or not 0 <= cycles <= 60:
                raise HTTPError(400, "Los ciclos deben ser un entero de 0 a 60")
            if cycles == 0:
                self.controller.set_cycles(0)
                self._changed()
                return self.snapshot()
        if (payload.get("session") != self.boot_id
                or type(payload.get("revision")) is not int
                or payload["revision"] != self.revision):
            raise HTTPError(409, "El estado cambio; revisar antes de enviar otra orden")
        if action == "cycles":
            self.controller.set_cycles(cycles)
        elif action == "mode":
            mode = payload.get("mode")
            if mode not in ("constant", "variable"):
                raise HTTPError(400, "Modo invalido")
            self.controller.set_mode(mode)
        elif action == "start":
            if status["requested_cycles"] == 0:
                raise HTTPError(400, "Seleccionar al menos un ciclo antes de iniciar")
            self.controller.start()
        else:
            raise HTTPError(404, "Operacion no encontrada")
        self._changed()
        return self.snapshot()


class HornoWebServer:
    def __init__(self, state, request_timeout_ms=2500, max_clients=4):
        self.state = state
        self.timeout = request_timeout_ms / 1000
        self.max_clients = max_clients
        self.active_clients = 0
        self.page = PAGE.encode("utf-8")

    async def _request(self, reader):
        first, headers, initial = await read_head(reader)
        parts = first.split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
            raise HTTPError(400, "Solicitud HTTP invalida")
        method, path, _ = parts
        path, _, query = path.partition("?")
        if method == "GET":
            if path == "/":
                return 200, "text/html; charset=utf-8", self.page
            if path == "/api/status":
                snapshot = self.state.snapshot()
                c = snapshot["control"]
                token = "-".join(str(value) for value in (
                    snapshot["session"], snapshot["control_revision"], snapshot["measurement_id"],
                    c["enabled"], c["fault"], c["synchronized"], c["active_cycles"], c["active_mode"],
                    snapshot["temperature"]["valid"],
                    snapshot["sensorwatts"]["valid"], snapshot["sensorwatts"]["error"],
                    snapshot["network"]["connected"]))
                # El token viaja como texto hexadecimal, sin caracteres reservados de URL.
                token = binascii.hexlify(token.encode()).decode()
                if query == "since=" + token:
                    return 204, "application/json", ""
                snapshot["update_token"] = token
                return 200, "application/json; charset=utf-8", json.dumps(snapshot)
            raise HTTPError(404, "Ruta no encontrada")
        if method != "POST":
            raise HTTPError(405, "Metodo no permitido")
        if headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPError(415, "Enviar application/json")
        origin = headers.get("origin")
        if origin and origin.lower() != "http://" + headers.get("host", "").lower():
            raise HTTPError(403, "Origen no permitido")
        paths = {"/api/cycles": "cycles", "/api/start": "start", "/api/stop": "stop", "/api/mode": "mode"}
        if path not in paths:
            raise HTTPError(404, "Ruta no encontrada")
        body = await read_body(reader, headers, initial, limit=256,
                               allow_eof=False, allow_chunked=False)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise HTTPError(400, "JSON invalido")
        result = self.state.command(paths[path], payload)
        return 200, "application/json; charset=utf-8", json.dumps(result)

    async def client(self, reader, writer):
        if self.active_clients >= self.max_clients:
            try:
                await asyncio.wait_for(send_response(writer, 503, "text/plain", "Servidor ocupado"), 0.5)
            except (OSError, asyncio.TimeoutError):
                pass
            finally:
                await close_stream(writer)
            return
        self.active_clients += 1
        try:
            try:
                response = await asyncio.wait_for(self._request(reader), self.timeout)
            except HTTPError as error:
                response = (error.status, "application/json; charset=utf-8",
                            json.dumps({"ok": False, "error": error.message, "state": self.state.snapshot()}))
            except asyncio.TimeoutError:
                response = (400, "application/json", '{"ok":false,"error":"Solicitud incompleta"}')
            except (OSError, UnicodeError):
                return
            except Exception as error:
                self.state.stop()
                print("Error interno Web; salida detenida:", error)
                response = (500, "application/json", '{"ok":false,"error":"Error interno; control detenido"}')
            await asyncio.wait_for(send_response(writer, *response), 5)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            self.active_clients -= 1
            await close_stream(writer)
