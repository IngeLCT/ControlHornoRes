"""PID de calefaccion y registro del experimento; sin dependencias de hardware."""
from config import (PID_KP, PID_KI, PID_KD, PID_PERIOD_MS, PID_D_FILTER_S,
                    PID_TEMP_STALE_MS, PID_TEMP_LIMIT_C)
from http_pico import HTTPError
try:
    from time import ticks_diff
except ImportError:
    def ticks_diff(a, b):
        return ((a - b + 0x20000000) & 0x3fffffff) - 0x20000000


class PID:
    """Ganancias en segundos; derivada filtrada de la medida y anti-windup."""
    def __init__(self, kp=PID_KP, ki=PID_KI, kd=PID_KD, derivative_filter_s=PID_D_FILTER_S):
        if any(not isinstance(v, (int, float)) or v != v or v < 0 or v > 1e6
               for v in (kp, ki, kd, derivative_filter_s)):
            raise ValueError("Ganancias PID invalidas")
        self.kp, self.ki, self.kd = kp, ki, kd
        self.tau = derivative_filter_s
        self.reset()

    def reset(self):
        self.integral = 0.0
        self.derivative = 0.0
        self.previous = None
        self.output = 0.0

    def compute(self, target, temperature, dt):
        if dt <= 0:
            raise ValueError("Periodo PID invalido")
        error = target - temperature
        slope = 0.0 if self.previous is None else (temperature - self.previous) / dt
        weight = dt / (self.tau + dt)
        self.derivative += weight * (slope - self.derivative)
        p = self.kp * error
        d = -self.kd * self.derivative
        candidate = max(0.0, min(100.0, self.integral + self.ki * error * dt))
        proposed = p + candidate + d
        if not ((proposed > 100 and error > 0) or (proposed < 0 and error < 0)):
            self.integral = candidate
        self.output = max(0.0, min(100.0, p + self.integral + d))
        self.previous = temperature
        return self.output


class TemperaturePID:
    BUFFER_LIMIT = 32
    CLIENT_TIMEOUT_MS = 10000

    def __init__(self, state):
        self.state = state
        self.algorithm = PID()
        self.target = 30
        self.active = False
        self.status = "idle"
        self.reason = ""
        self.run = None
        self.records = []
        self.total = self.acknowledged = 0
        self.output = 0.0
        self.input = None
        self.error = None
        self.last_at = None

    def set_target(self, target):
        if type(target) is not int or not 30 <= target <= 300 or target % 10:
            raise HTTPError(400, "Temperatura objetivo: de 30 a 300 C en pasos de 10")
        self.target = target

    def set_gains(self, kp, ki, kd):
        # Validar las tres antes de cambiar cualquiera; no reiniciar el PID activo.
        if any(type(value) not in (int, float) or value != value
               or not 0 <= value <= 1e6 for value in (kp, ki, kd)):
            raise HTTPError(400, "Kp, Ki y Kd deben ser numeros de 0 a 1000000")
        self.algorithm.kp, self.algorithm.ki, self.algorithm.kd = kp, ki, kd

    def temperature(self):
        state = self.state
        reading = state.temperature
        if reading is None or state.temperature_at is None:
            return None
        age = ticks_diff(state.clock(), state.temperature_at)
        value = reading.get("cvd_filtered_c")
        if (not reading.get("valid") or not reading.get("cvd_valid")
                or not 0 <= age <= PID_TEMP_STALE_MS
                or type(value) not in (int, float) or value != value or not 0 <= value <= 1000):
            return None
        return value

    def start(self):
        state = self.state
        if self.active or state.control_test.active or state.controller.get_status()["enabled"]:
            raise HTTPError(409, "Detener el experimento anterior antes de iniciar PID")
        temperature = self.temperature()
        if temperature is None:
            raise HTTPError(409, "Esperar una temperatura CVD valida y reciente")
        if temperature >= PID_TEMP_LIMIT_C:
            raise HTTPError(409, "Temperatura por encima del limite PID")
        if not state.wifi_connected or not state.snapshot()["sensorwatts"]["valid"]:
            raise HTTPError(409, "Esperar Wi-Fi y SensorWatts para registrar el experimento")
        self.algorithm.reset()
        self.started_at = self.client_at = self.last_new_at = state.clock()
        self.last_at = None
        self.run = state.boot_id + "-pid-" + str(state.revision + 1)
        self.records = []
        self.total = self.acknowledged = 0
        self.input = temperature
        self.error = self.target - temperature
        self.output = self.algorithm.compute(self.target, temperature, PID_PERIOD_MS / 1000)
        self.active = True
        self.status = "running"
        self.reason = ""
        try:
            state.controller.set_mode("variable")
            state.controller.set_cycles(self.cycles(), stop_on_zero=False)
            state.controller.start()
            self.last_at = state.clock()
        except Exception:
            self.finish("error", "No se pudo iniciar el controlador PID")
            raise

    def cycles(self):
        return max(0, min(60, int(self.output * 60 / 100 + 0.5)))

    def finish(self, status, reason):
        self.active = False
        self.status, self.reason = status, reason
        self.output = 0.0
        self.algorithm.reset()
        self.state.controller.set_cycles(0)
        self.state.controller.stop()
        self.state._changed()

    def tick(self):
        if not self.active:
            return
        state = self.state
        now = state.clock()
        control = state.controller.get_status()
        problem = None
        temperature = self.temperature()
        if not control["enabled"]:
            problem = "Control detenido: " + control["fault"]
        elif control["requested_mode"] != "variable":
            problem = "PID requiere Tiempo Variable"
        elif not state.wifi_connected:
            problem = "Wi-Fi desconectado"
        elif temperature is None:
            problem = "Temperatura CVD invalida o caducada"
        elif temperature >= PID_TEMP_LIMIT_C:
            problem = "Limite de temperatura PID alcanzado"
        elif ticks_diff(now, self.client_at) > self.CLIENT_TIMEOUT_MS:
            problem = "El navegador dejo de confirmar el registro PID"
        elif ticks_diff(now, self.last_new_at) > state.stale_ms:
            problem = "SensorWatts dejo de entregar mediciones nuevas"
        if problem:
            self.finish("error", problem)
            return
        elapsed = ticks_diff(now, self.last_at)
        if elapsed < PID_PERIOD_MS:
            return
        self.input = temperature
        self.error = self.target - temperature
        self.output = self.algorithm.compute(self.target, temperature, min(5.0, elapsed / 1000))
        state.controller.set_cycles(self.cycles(), stop_on_zero=False)
        self.last_at = now

    def measurement(self):
        if not self.active:
            return
        state = self.state
        self.last_new_at = state.clock()
        self.tick()
        if not self.active:
            return
        if len(self.records) >= self.BUFFER_LIMIT:
            self.finish("error", "Cola de registro PID llena")
            return
        control = state.controller.get_status()
        sw = state.sensorwatts
        reading = state.measurement_temperature
        value = reading.get("cvd_filtered_c")
        self.total += 1
        self.records.append((self.total, control["requested_cycles"], control["requested_cycles"] * 100.0 / 60,
                             sw["time_s"], sw["voltage_v"], sw["current_a"], sw["power_w"], value,
                             ticks_diff(state.clock(), self.started_at) / 1000,
                             self.target, self.target - value, self.output,
                             control["active_cycles"] * 100.0 / 60, reading.get("cvd_temperature_c"),
                             self.algorithm.kp, self.algorithm.ki, self.algorithm.kd))

    def acknowledge(self, run, sequence):
        if run != self.run or type(sequence) is not int or not self.acknowledged <= sequence <= self.total:
            raise HTTPError(409, "Confirmacion PID invalida")
        self.acknowledged = sequence
        self.records = [row for row in self.records if row[0] > sequence]
        self.client_at = self.state.clock()

    def snapshot(self):
        return {"run": self.run, "active": self.active, "status": self.status, "reason": self.reason,
                "target_c": self.target, "input_c": self.input, "error_c": self.error,
                "output_percent": self.output, "requested_cycles": self.cycles() if self.active else 0,
                "kp": self.algorithm.kp, "ki": self.algorithm.ki, "kd": self.algorithm.kd,
                "total": self.total, "acknowledged": self.acknowledged}
