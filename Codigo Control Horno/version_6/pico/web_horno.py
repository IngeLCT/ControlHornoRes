"""Estado, ordenes de control y servidor Web del horno."""
import asyncio
import binascii
import json
import os
from http_pico import HTTPError, read_head, read_body, send_response, close_stream
from pid_horno import TemperaturePID
from config import HOST_TIMEOUT_MS


try:
    from time import ticks_ms, ticks_diff
except ImportError:
    import time
    def ticks_ms():
        return int(time.monotonic() * 1000) & 0x3fffffff
    def ticks_diff(a, b):
        return ((a - b + 0x20000000) & 0x3fffffff) - 0x20000000


class ControlTest:
    active = False
    def snapshot(self):
        return {"active": False}


class HornoState:
    def __init__(self, controller, stale_ms=HOST_TIMEOUT_MS, clock=None, preview=False):
        self.controller = controller
        self.clock = clock or ticks_ms
        self.stale_ms = stale_ms
        self.preview = preview
        self.boot_id = binascii.hexlify(os.urandom(8)).decode()
        self.revision = 0
        self.snapshot_sequence = 0
        self.command_cache = []  # Maximo 32 ordenes; sin historial ilimitado en RAM.
        initial = controller.get_status()
        self._signature = (initial["enabled"], initial["fault"])
        self.temperature = None
        self.temperature_at = None
        self.wifi_connected = False
        self.ip = ""
        self.wifi_pm = "pendiente"
        self.wifi_rssi = None
        self.wifi_reconnects = 0
        self.wifi_seen = False
        self.host_at = None
        self.recording_ready = False
        self.sensor_ready = False
        self.storage_ready = False
        self.control_test = ControlTest()
        self.pid = TemperaturePID(self)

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
        self.pid.tick(new_sample=True)

    def host_ready(self):
        return self.host_at is not None and 0 <= ticks_diff(self.clock(), self.host_at) <= self.stale_ms and self.recording_ready

    def supervise(self):
        if self.controller.get_status()["enabled"] and not self.host_ready():
            self.stop()

    def stop(self):
        if self.pid.active:
            self.pid.finish("stopped", "PID detenido por el usuario o la conexion")
            return
        if self.control_test.active:
            self.control_test.finish("stopped", "Prueba detenida por el usuario o la conexion")
            return
        self.controller.stop()
        self._changed()

    def snapshot(self):
        self.snapshot_sequence += 1
        control = self._observe()
        now = self.clock()
        programmed = control["active_cycles"] if control["enabled"] else 0
        control["programmed_cycles"] = programmed
        control["requested_percent"] = control["requested_cycles"] * 100.0 / 60
        control["active_percent"] = programmed * 100.0 / 60
        control["on_ms"] = programmed * 1000.0 / 60
        control["off_ms"] = (60 - programmed) * 1000.0 / 60
        control["active_half_cycles"] = programmed * 2
        control["inactive_half_cycles"] = (60 - programmed) * 2
        temp_age = ticks_diff(now, self.temperature_at) if self.temperature_at is not None else None
        temperature = self.temperature
        temp_fresh = (temperature is not None and temp_age is not None
                      and 0 <= temp_age <= 3500)
        temp_valid = temp_fresh and temperature["valid"] and temperature.get("cvd_valid", False)
        cvd_valid = temp_valid and temperature.get("cvd_valid", False)
        return {
            "ok": True, "protocol_version": 2, "session": self.boot_id,
            "snapshot_sequence": self.snapshot_sequence, "control_revision": self.revision,
            "preview": self.preview, "control": control,
            "network": {"connected": self.wifi_connected, "ip": self.ip,
                        "rssi_dbm": self.wifi_rssi, "power_management": self.wifi_pm,
                        "reconnects": self.wifi_reconnects},
            "host": {"connected": self.host_at is not None and 0 <= ticks_diff(now, self.host_at) <= self.stale_ms,
                     "age_ms": ticks_diff(now, self.host_at) if self.host_at is not None else None,
                     "sensor_ready": self.sensor_ready, "storage_ready": self.storage_ready,
                     "ready": self.host_ready()},
            "test": self.control_test.snapshot(),
            "pid": self.pid.snapshot(),
            "temperature": {"valid": bool(temp_valid), "age_ms": temp_age,
                            "cvd_valid": bool(cvd_valid),
                            "cvd_temperature_c": temperature.get("cvd_temperature_c") if cvd_valid else None,
                            "cvd_filtered_c": temperature.get("cvd_filtered_c") if cvd_valid else None},

        }

    def command(self, action, payload):
        if not isinstance(payload, dict):
            raise HTTPError(400, "Se esperaba un objeto JSON")
        command_id = payload.get("command_id")
        if action == "heartbeat":
            return self._command(action, payload)
        if command_id is not None:
            if not isinstance(command_id, str) or not 1 <= len(command_id) <= 64:
                raise HTTPError(400, "Identificador de orden invalido")
            # El JSON se guarda como texto acotado, sin otra copia completa del estado.
            signature = json.dumps([action, payload])
            for previous_id, previous_signature, revision in self.command_cache:
                if previous_id == command_id:
                    if signature != previous_signature:
                        raise HTTPError(409, "Identificador reutilizado con otra orden")
                    if action in ("stop", "pid_stop") or (action == "power" and payload.get("percent") == 0):
                        self._command(action, payload)  # Apagado siempre tiene prioridad.
                    result = self.snapshot()
                    result["command"] = {"id": command_id, "accepted": True,
                                         "accepted_revision": revision, "duplicate": True}
                    return result
        result = self._command(action, payload)
        if command_id is not None:
            self.command_cache.append((command_id, signature, self.revision))
            if len(self.command_cache) > 32:
                self.command_cache.pop(0)
            result["command"] = {"id": command_id, "accepted": True,
                                 "accepted_revision": self.revision, "duplicate": False}
        return result

    def _command(self, action, payload):
        status = self._observe()
        if not isinstance(payload, dict):
            raise HTTPError(400, "Se esperaba un objeto JSON")
        if action == "stop":
            # Las peticiones de apagado siempre tienen prioridad, incluso antiguas.
            self.stop()
            return self.snapshot()
        if action == "pid_stop":
            self.stop()
            return self.snapshot()
        if action == "power":
            percent = payload.get("percent")
            if type(percent) is not int or not 0 <= percent <= 100 or percent % 10:
                raise HTTPError(400, "El porcentaje debe ser un entero de 0 a 100 en pasos de 10")
            if percent == 0:
                if self.pid.active:
                    self.pid.finish("stopped", "PID detenido al seleccionar 0 %")
                if self.control_test.active:
                    self.control_test.finish("stopped", "Prueba detenida al seleccionar 0 %")
                self.controller.set_cycles(0)
                self._changed()
                return self.snapshot()
        if action == "heartbeat":
            if payload.get("session") != self.boot_id:
                raise HTTPError(409, "Sesion invalida")
            self.sensor_ready = payload.get("sensor_ready") is True
            self.storage_ready = payload.get("storage_ready") is True
            self.recording_ready = (payload.get("ready") is True
                                    and self.storage_ready)
            self.host_at = self.clock()
            self.supervise()
            return self.snapshot()
        if (payload.get("session") != self.boot_id
                or type(payload.get("revision")) is not int
                or payload["revision"] != self.revision):
            raise HTTPError(409, "El estado cambio; revisar antes de enviar otra orden")
        if self.control_test.active:
            raise HTTPError(409, "Prueba Control activa; usar Detener antes de cambiar el control")
        if self.pid.active and action not in ("pid_target", "pid_gains"):
            raise HTTPError(409, "PID activo; usar Detener antes del control manual")
        if action == "pid_target":
            self.pid.set_target(payload.get("target_c"))
        elif action == "pid_gains":
            self.pid.set_gains(payload.get("kp"), payload.get("ki"), payload.get("kd"))
        elif action == "pid_start":
            self.pid.start()
        elif action == "power":
            self.controller.set_cycles(percent * 60 // 100)
        elif action == "mode":
            mode = payload.get("mode")
            if mode not in ("constant", "variable"):
                raise HTTPError(400, "Modo invalido")
            self.controller.set_mode(mode)
        elif action == "start":
            if status["requested_cycles"] == 0:
                raise HTTPError(400, "Seleccionar un porcentaje mayor que 0 antes de iniciar")
            if not self.host_ready():
                raise HTTPError(409, "Aplicacion sin registro disponible")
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


    async def _request(self, reader):
        first, headers, initial = await read_head(reader)
        parts = first.split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
            raise HTTPError(400, "Solicitud HTTP invalida")
        method, path, _ = parts
        path, _, query = path.partition("?")
        if method == "GET":
            if path == "/api/status":
                return 200, "application/json; charset=utf-8", json.dumps(self.state.snapshot())
            raise HTTPError(404, "Ruta no encontrada")
        if method != "POST":
            raise HTTPError(405, "Metodo no permitido")
        if headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPError(415, "Enviar application/json")
        origin = headers.get("origin")
        if origin and origin.lower() != "http://" + headers.get("host", "").lower():
            raise HTTPError(403, "Origen no permitido")
        paths = {"/api/power": "power", "/api/start": "start", "/api/stop": "stop", "/api/mode": "mode",
                 "/api/heartbeat": "heartbeat"}
        paths.update({"/api/pid/start": "pid_start", "/api/pid/stop": "pid_stop",
                      "/api/pid/target": "pid_target",
                      "/api/pid/gains": "pid_gains"})
        if path not in paths:
            raise HTTPError(404, "Ruta no encontrada")
        body = await read_body(reader, headers, initial, limit=512,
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
