"""Estado, ordenes de control y servidor Web del horno."""
import asyncio
import binascii
import json
import os
from http_pico import HTTPError, read_head, read_body, send_response, close_stream
from web_ui import PAGE
from pid_horno import TemperaturePID


try:
    from time import ticks_ms, ticks_diff
except ImportError:
    import time
    def ticks_ms():
        return int(time.monotonic() * 1000) & 0x3fffffff
    def ticks_diff(a, b):
        return ((a - b + 0x20000000) & 0x3fffffff) - 0x20000000


class ControlTest:
    """Barrido de 10 a 100 %; cola acotada hasta confirmar guardado en IndexedDB."""
    PERIOD_MS = 30000
    SAMPLES = 30
    BUFFER_LIMIT = 32
    CLIENT_TIMEOUT_MS = 10000

    def __init__(self, state):
        self.state = state
        self.run = None
        self.active = False
        self.status = "idle"
        self.reason = ""
        self.cycles = 0
        self.percent = 0
        self.samples = 0
        self.total = 0
        self.records = []
        self.started_at = None
        self.step_at = None
        self.last_new_at = None
        self.client_at = None
        self.acknowledged = 0

    def start(self):
        state = self.state
        status = state.controller.get_status()
        if self.active or status["enabled"]:
            raise HTTPError(409, "Detener el control antes de iniciar la prueba")
        if not state.wifi_connected or not state.snapshot()["sensorwatts"]["valid"]:
            raise HTTPError(409, "Esperar conexion Wi-Fi y una lectura valida de SensorWatts")
        now = state.clock()
        self.run = state.boot_id + "-" + str(state.revision + 1)
        self.active = True
        self.status = "running"
        self.reason = ""
        self.percent = 10
        self.cycles = 6
        self.samples = self.total = self.acknowledged = 0
        self.records = []
        self.started_at = self.last_new_at = self.client_at = now
        self.step_at = None
        try:
            state.controller.set_cycles(self.cycles)
            state.controller.start()
        except Exception:
            self.finish("error", "No se pudo iniciar el controlador")
            raise

    def finish(self, status, reason):
        self.active = False
        self.status = status
        self.reason = reason
        self.state.controller.stop()
        self.state._changed()

    def tick(self):
        if not self.active:
            return
        state = self.state
        now = state.clock()
        control = state.controller.get_status()
        if not control["enabled"]:
            self.finish("error", "Control detenido: " + control["fault"])
            return
        if not state.wifi_connected:
            self.finish("error", "Wi-Fi desconectado")
            return
        if ticks_diff(now, self.client_at) > self.CLIENT_TIMEOUT_MS:
            self.finish("error", "El navegador dejo de confirmar el registro")
            return
        if ticks_diff(now, self.last_new_at) > state.stale_ms:
            self.finish("error", "SensorWatts dejo de entregar mediciones nuevas")
            return
        if not (control["synchronized"] and control["active_cycles"] == self.cycles
                and control["active_mode"] == control["requested_mode"]):
            return
        if self.step_at is None:
            self.step_at = now
        if self.samples < self.SAMPLES or ticks_diff(now, self.step_at) < self.PERIOD_MS:
            return
        if self.percent == 100:
            self.finish("completed", "Prueba terminada: 10 niveles y 300 mediciones")
        else:
            self.percent += 10
            self.cycles = self.percent * 60 // 100
            self.samples = 0
            self.step_at = None
            state.controller.set_cycles(self.cycles)
            state._changed()

    def measurement(self):
        if not self.active:
            return
        now = self.state.clock()
        self.last_new_at = now
        self.tick()
        if not self.active or self.step_at is None or self.samples >= self.SAMPLES:
            return
        control = self.state.controller.get_status()
        if control["active_cycles"] != self.cycles:
            return
        if len(self.records) >= self.BUFFER_LIMIT:
            self.finish("error", "El navegador no pudo guardar el registro a tiempo")
            return
        state = self.state
        temperature = state.measurement_temperature
        age = ticks_diff(now, state.measurement_temperature_at) if state.measurement_temperature_at is not None else -1
        valid = temperature is not None and temperature["valid"] and 0 <= age <= 3500
        cvd_valid = valid and temperature.get("cvd_valid", False)
        sw = state.sensorwatts
        self.total += 1
        self.samples += 1
        self.records.append((self.total, self.cycles, self.percent,
                             sw["time_s"], sw["voltage_v"], sw["current_a"], sw["power_w"],
                             temperature.get("cvd_filtered_c") if cvd_valid else None,
                             ticks_diff(now, self.started_at) / 1000.0))
        self.tick()

    def acknowledge(self, run, sequence):
        if run != self.run or type(sequence) is not int or not self.acknowledged <= sequence <= self.total:
            raise HTTPError(409, "Confirmacion de prueba invalida")
        self.acknowledged = sequence
        self.records = [row for row in self.records if row[0] > sequence]
        self.client_at = self.state.clock()

    def snapshot(self):
        elapsed = ticks_diff(self.state.clock(), self.step_at) if self.step_at is not None else 0
        return {"run": self.run, "active": self.active, "status": self.status,
                "reason": self.reason, "cycles": self.cycles, "percent": self.percent,
                "samples": self.samples, "target_total": 300,
                "total": self.total, "acknowledged": self.acknowledged,
                "step_elapsed_s": max(0, elapsed) / 1000.0}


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
        self.control_test = ControlTest(self)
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

    def update_sensorwatts(self, reading):
        if self.sensorwatts is None or self.sensorwatts["time_s"] != reading["time_s"]:
            self.measurement_id += 1
            self.measurement_temperature = dict(self.temperature) if self.temperature is not None else None
            self.measurement_temperature_at = self.temperature_at
            self.sensorwatts = dict(reading)
            new_measurement = True
        else:
            new_measurement = False
        self.sensorwatts_at = self.clock()
        self.sensorwatts_error = None
        if new_measurement:
            self.control_test.measurement()
            self.pid.measurement()

    def sensorwatts_failed(self, error):
        self.sensorwatts_error = str(error)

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
        temp_age = ticks_diff(now, self.measurement_temperature_at) if self.measurement_temperature_at is not None else None
        temperature = self.measurement_temperature
        temp_fresh = (temperature is not None and temp_age is not None
                      and 0 <= temp_age <= 3500)
        temp_valid = temp_fresh and temperature["valid"] and temperature.get("cvd_valid", False)
        cvd_valid = temp_valid and temperature.get("cvd_valid", False)
        sw_age = ticks_diff(now, self.sensorwatts_at) if self.sensorwatts_at is not None else None
        sw_valid = (self.sensorwatts is not None and self.sensorwatts_error is None
                    and sw_age is not None and 0 <= sw_age <= self.stale_ms)
        return {
            "ok": True, "session": self.boot_id, "control_revision": self.revision,
            "preview": self.preview, "control": control, "measurement_id": self.measurement_id,
            "network": {"connected": self.wifi_connected, "ip": self.ip},
            "test": self.control_test.snapshot(),
            "pid": self.pid.snapshot(),
            "temperature": {"valid": bool(temp_valid), "age_ms": temp_age,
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
        if action == "pid_stop":
            if self.pid.active:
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
        if action in ("test_ack", "pid_ack"):
            if payload.get("session") != self.boot_id:
                raise HTTPError(409, "Sesion de prueba invalida")
            experiment = self.pid if action == "pid_ack" else self.control_test
            experiment.acknowledge(payload.get("run"), payload.get("sequence"))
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
        elif action == "test_start":
            self.control_test.start()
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
                    snapshot["network"]["connected"], snapshot["test"]["run"],
                    snapshot["test"]["status"], snapshot["test"]["total"],
                    snapshot["pid"]["run"], snapshot["pid"]["status"], snapshot["pid"]["total"]))
                # El token viaja como texto hexadecimal, sin caracteres reservados de URL.
                token = binascii.hexlify(token.encode()).decode()
                if query == "since=" + token:
                    return 204, "application/json", ""
                snapshot["update_token"] = token
                return 200, "application/json; charset=utf-8", json.dumps(snapshot)
            if path in ("/api/test/records", "/api/pid/records"):
                values = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
                channel = "pid" if path == "/api/pid/records" else "test"
                test = self.state.pid if channel == "pid" else self.state.control_test
                if not test.run or values.get("run") != test.run:
                    raise HTTPError(409, "Prueba no disponible; revisar la sesion")
                try:
                    after = int(values.get("after", "0"))
                except ValueError:
                    raise HTTPError(400, "Secuencia invalida")
                if not test.acknowledged <= after <= test.total:
                    raise HTTPError(409, "Secuencia fuera del registro disponible")
                return 200, "application/json; charset=utf-8", json.dumps({
                    "ok": True, "run": test.run, "records": [row for row in test.records if row[0] > after],
                    channel: test.snapshot()})
            raise HTTPError(404, "Ruta no encontrada")
        if method != "POST":
            raise HTTPError(405, "Metodo no permitido")
        if headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPError(415, "Enviar application/json")
        origin = headers.get("origin")
        if origin and origin.lower() != "http://" + headers.get("host", "").lower():
            raise HTTPError(403, "Origen no permitido")
        paths = {"/api/power": "power", "/api/start": "start", "/api/stop": "stop", "/api/mode": "mode",
                 "/api/test/start": "test_start", "/api/test/ack": "test_ack"}
        paths.update({"/api/pid/start": "pid_start", "/api/pid/stop": "pid_stop",
                      "/api/pid/target": "pid_target", "/api/pid/ack": "pid_ack",
                      "/api/pid/gains": "pid_gains"})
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
