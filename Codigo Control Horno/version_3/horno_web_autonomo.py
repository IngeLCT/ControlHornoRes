# GENERADO por generar_horno_web.py. Inicio en STOP. GP10 sin cambios.

# Fuente: burst_fire.py
"""Burst fire para MicroPython RP2. GP de salida dedicado; una SM PIO exclusiva.

Los contadores describen solicitudes programadas, nunca corriente medida.
Ver README_BURST_FIRE.md antes de conectar la carga.
"""
from machine import Pin, disable_irq, enable_irq
from time import ticks_us, ticks_diff
import micropython
import rp2

micropython.alloc_emergency_exception_buf(128)


@rp2.asm_pio(out_init=rp2.PIO.OUT_LOW, set_init=rp2.PIO.OUT_LOW,
             out_shiftdir=rp2.PIO.SHIFT_RIGHT)
def _timed_output():
    # Palabra: [reserva watchdog:15][nivel:1][retardo:16].
    # 1 MHz: retardo en us, reserva en vueltas de 5 us.
    wrap_target()
    label("command")
    set(x, 0)
    pull(noblock)             # FIFO vacia -> OSR = X = 0
    mov(x, osr)
    jmp(not_x, "idle")
    out(x, 16)
    label("delay")
    jmp(x_dec, "delay")
    out(pins, 1)
    out(y, 15)
    jmp("command")
    label("idle")
    jmp(y_dec, "command")
    set(pins, 0)             # Apagado independiente del interprete/CPU
    irq(rel(0))
    label("latched")
    jmp("latched")          # Ningun comando posterior puede reactivar
    wrap()


_FAULT_NAMES = ("NONE", "STOP", "ZERO_REQUEST", "SIGNAL_TIMEOUT",
                "INVALID_EDGE", "FREQUENCY", "TIMING", "CLOSED")
_COUNTER_MASK = 0x0fffffff   # Mantener enteros pequenos en ISR (wrap explicito).


def bresenham_pattern(n, window=60):
    """Programa nominal, calculado fuera de la ISR. Primer ciclo ON si n>0."""
    if type(n) is not int or type(window) is not int or window <= 0 or not 0 <= n <= window:
        raise ValueError("Cantidad de ciclos invalida")
    error = window - n if n else 0
    result = []
    for _ in range(window):
        error += n
        if error >= window:
            error -= window
            result.append(1)
        else:
            result.append(0)
    return result


class BurstFireController:
    def __init__(self, zero_cross_pin, output_pin, mains_frequency=60,
                 window_cycles=60, advance_us=500, timeout_us=25000,
                 min_frequency=55, max_frequency=65, sync_edges=8,
                 glitch_us=1000, interval_tolerance_us=1500,
                 max_jitter_us=800, max_irq_work_us=500,
                 pio_latency_us=10, state_machine=0,
                 stop_pin=None, stop_active_level=0):
        # Forzar LOW incluso si una validacion posterior falla.
        self._output = Pin(output_pin, Pin.OUT, value=0)
        integers = (zero_cross_pin, output_pin, mains_frequency, window_cycles,
                    advance_us, timeout_us, min_frequency, max_frequency,
                    sync_edges, glitch_us, interval_tolerance_us, max_jitter_us,
                    max_irq_work_us, pio_latency_us, state_machine)
        if any(type(v) is not int for v in integers):
            raise ValueError("Los parametros de temporizacion/GPIO deben ser enteros")
        if (not 0 <= zero_cross_pin <= 28 or not 0 <= output_pin <= 28
                or zero_cross_pin == output_pin):
            raise ValueError("GPIO invalidas o repetidas")
        if window_cycles != 60:
            raise ValueError("Esta implementacion utiliza ventanas de 60 ciclos")
        if not 40 <= min_frequency < mains_frequency < max_frequency <= 80:
            raise ValueError("Rango de frecuencia invalido")
        if not 4 <= sync_edges <= 120 or not 0 <= state_machine <= 11:
            raise ValueError("sync_edges/SM fuera de rango")
        if not 0 <= interval_tolerance_us <= 2500:
            raise ValueError("Tolerancia de intervalo fuera de rango")
        if not 20 <= max_irq_work_us <= 1000 or not 0 <= pio_latency_us <= 500:
            raise ValueError("Presupuesto de ISR/latencia invalido")
        self._min_cycle = 1000000 // max_frequency
        self._max_cycle = (1000000 + min_frequency - 1) // min_frequency
        self._min_half = self._min_cycle // 2 - interval_tolerance_us
        self._max_half = self._max_cycle // 2 + interval_tolerance_us
        if not 0 <= advance_us < self._min_half - max_irq_work_us - 100:
            raise ValueError("Anticipacion demasiado grande")
        if not 0 < glitch_us < self._min_half or not 0 < max_jitter_us <= 2000:
            raise ValueError("Filtro de ruido/jitter invalido")
        if not 2 * self._max_half < timeout_us <= 35000:
            raise ValueError("timeout debe superar dos semiciclos y ser <=35000 us")
        if stop_pin is not None and (type(stop_pin) is not int
                or not 0 <= stop_pin <= 28
                or stop_pin in (zero_cross_pin, output_pin)):
            raise ValueError("GPIO STOP invalida")
        if stop_active_level not in (0, 1):
            raise ValueError("Polaridad STOP invalida")
        self._window = window_cycles
        self._nominal_half = 500000 // mains_frequency
        self._advance = advance_us
        self._timeout = timeout_us
        self._sync_required = sync_edges
        self._glitch = glitch_us
        self._max_jitter = max_jitter_us
        self._max_irq_work = max_irq_work_us
        self._pio_latency = pio_latency_us
        self._requested = 0
        self._requested_mode = 0
        self._active_mode = 0
        self._active = 0
        self._position = -1
        self._bresenham_error = 0
        self._target = 0
        self._enabled = False
        self._sync = False
        self._closed = False
        self._fault = 1
        self._last_us = 0
        self._last_level = -1
        self._last_interval = 0
        self._valid_run = 0
        self._high_us = self._nominal_half
        self._low_us = self._nominal_half
        self._high_seen = False
        self._low_seen = False
        self._raw_edges = 0
        self._accepted = 0
        self._rejected = 0
        self._losses = 0
        self._timing_errors = 0
        self._windows = 0
        self._programmed = 0
        self._stop_level = stop_active_level
        self._stop_pin = None
        self._zc = Pin(zero_cross_pin, Pin.IN)
        self._sm = rp2.StateMachine(state_machine)
        self._low_instruction = rp2.asm_pio_encode("set(pins, 0)", 0)
        # Referencias creadas fuera de ISR; no crear bound methods en callbacks.
        self._edge_callback = self._on_edge
        self._timeout_callback = self._on_pio_timeout
        self._stop_callback = self._on_stop
        self._sm.init(_timed_output, freq=1000000,
                      out_base=self._output, set_base=self._output)
        self._sm.irq(self._timeout_callback, hard=True)
        if stop_pin is not None:
            pull = Pin.PULL_UP if stop_active_level == 0 else Pin.PULL_DOWN
            self._stop_pin = Pin(stop_pin, Pin.IN, pull)
            trigger = Pin.IRQ_FALLING if stop_active_level == 0 else Pin.IRQ_RISING
            self._stop_pin.irq(self._stop_callback, trigger=trigger, hard=True)
        try:
            self._zc.irq(self._edge_callback,
                         trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, hard=True)
        except Exception:
            self._sm.active(0)
            self._sm.exec(self._low_instruction)
            if self._stop_pin is not None:
                self._stop_pin.irq(handler=None)
            raise

    def _off(self, reason):
        self._sm.active(0)
        # Cancela tambien un retardo actualmente en curso. Instruccion numerica.
        self._sm.exec(self._low_instruction)
        self._enabled = False
        self._target = 0
        self._active = 0
        self._position = -1
        self._bresenham_error = 0
        self._sync = False
        self._valid_run = 0
        self._last_level = -1
        self._last_interval = 0
        self._high_seen = False
        self._low_seen = False
        self._fault = reason

    def _fail(self, reason):
        if self._sync:
            self._losses = (self._losses + 1) & _COUNTER_MASK
        if reason == 6:
            self._timing_errors = (self._timing_errors + 1) & _COUNTER_MASK
        self._off(reason)

    def _on_pio_timeout(self, sm):
        # PIO ya ha bajado y enclavado la salida antes de esta ISR.
        self._fail(3)

    def _on_stop(self, pin):
        if pin.value() == self._stop_level:
            self._off(1)

    def _send(self, target, delay_us, edge_us):
        # Una sola palabra por cruce. FIFO ocupada significa atraso: no esperar.
        if self._sm.tx_fifo() != 0:
            self._fail(6)
            return False
        elapsed = ticks_diff(ticks_us(), edge_us)
        if elapsed > self._max_irq_work:
            self._fail(6)
            return False
        if delay_us:
            delay_us -= elapsed + self._pio_latency
            if delay_us < 0:
                self._fail(6)
                return False
        # <=timeout desde el cruce, incluso durante el retardo PIO.
        # Margen 50 us para instrucciones, FIFO e interfaz Python/C.
        lease = (self._timeout - elapsed - delay_us - 50) // 5
        word = (lease << 17) | (target << 16) | delay_us
        self._sm.put(word)   # No bloquea: FIFO verificada, productor unico.
        return True

    def _on_edge(self, pin):
        now = ticks_us()
        level = pin.value()
        self._raw_edges = (self._raw_edges + 1) & _COUNTER_MASK
        # Despues de STOP/fallo no rearmar ni refrescar PIO.
        if not self._enabled:
            return
        if self._stop_pin is not None and self._stop_pin.value() == self._stop_level:
            self._off(1)
            return
        if self._last_level < 0:
            self._last_level = level
            self._last_us = now
            self._send(0, 0, now)
            return
        dt = ticks_diff(now, self._last_us)
        if dt < self._glitch:
            self._rejected = (self._rejected + 1) & _COUNTER_MASK
            return
        if level == self._last_level or not self._min_half <= dt <= self._max_half:
            self._rejected = (self._rejected + 1) & _COUNTER_MASK
            self._fail(4)
            return
        if self._last_interval and not self._min_cycle <= dt + self._last_interval <= self._max_cycle:
            self._rejected = (self._rejected + 1) & _COUNTER_MASK
            self._fail(5)
            return
        # Estimar por separado cada polaridad: admite asimetria del detector.
        previous = self._low_us if level else self._high_us
        seen = self._low_seen if level else self._high_seen
        if seen and abs(dt - previous) > self._max_jitter:
            self._rejected = (self._rejected + 1) & _COUNTER_MASK
            self._fail(6)
            return
        estimate = (previous * 3 + dt) // 4 if seen else dt
        if level:
            self._low_us = estimate
            self._low_seen = True
        else:
            self._high_us = estimate
            self._high_seen = True
        self._last_level = level
        self._last_us = now
        self._last_interval = dt
        self._accepted = (self._accepted + 1) & _COUNTER_MASK
        if self._valid_run < self._sync_required:
            self._valid_run += 1
        self._sync = self._valid_run >= self._sync_required
        if not self._sync:
            self._send(0, 0, now)
            return
        # Referencia de ciclo: SIEMPRE siguiente flanco ascendente.
        # Programar desde el descendente previo, despues de iniciar el ultimo
        # semiciclo. Nivel no cambia entre ventanas de 60/60.
        if level == 0:
            position = self._position + 1
            if position >= self._window:
                position = 0
            if position == 0:
                self._active = self._requested
                self._active_mode = self._requested_mode
                self._bresenham_error = self._window - self._active if self._active else 0
                self._windows = (self._windows + 1) & _COUNTER_MASK
            self._position = position
            if self._active_mode == 0:
                self._target = 1 if position < self._active else 0
            else:
                self._bresenham_error += self._active
                if self._bresenham_error >= self._window:
                    self._bresenham_error -= self._window
                    self._target = 1
                else:
                    self._target = 0
            if self._send(self._target, self._low_us - self._advance, now):
                if self._target:
                    self._programmed = (self._programmed + 1) & _COUNTER_MASK
        else:
            self._send(self._target, 0, now)  # Heartbeat, conserva nivel.

    def set_mode(self, mode):
        if self._closed:
            raise RuntimeError("Controlador cerrado")
        if mode not in ("constant", "variable"):
            raise ValueError("Modo invalido")
        irq_state = disable_irq()
        try:
            self._requested_mode = 0 if mode == "constant" else 1
        finally:
            enable_irq(irq_state)

    def set_cycles(self, n):
        if self._closed:
            raise RuntimeError("Controlador cerrado")
        if type(n) is not int or not 0 <= n <= self._window:
            raise ValueError("Ciclos: entero entre 0 y 60 (no bool/float)")
        irq_state = disable_irq()
        try:
            self._requested = n
            if n == 0:
                self._off(2)
        finally:
            enable_irq(irq_state)

    def get_cycles(self):
        return self._requested

    def get_power_percent(self):
        return self._requested * 100.0 / self._window

    def start(self):
        if self._closed:
            raise RuntimeError("Controlador cerrado")
        irq_state = disable_irq()
        try:
            if self._stop_pin is not None and self._stop_pin.value() == self._stop_level:
                raise RuntimeError("Liberar STOP antes de START")
            if self._enabled:
                return
            self._off(0)
            # init limpia FIFO y PC. restart solo NO limpia FIFO.
            self._sm.init(_timed_output, freq=1000000,
                          out_base=self._output, set_base=self._output)
            self._sm.exec(self._low_instruction)
            self._high_us = self._nominal_half
            self._low_us = self._nominal_half
            self._last_us = ticks_us()
            self._enabled = True
            self._send(0, 0, self._last_us)
            if self._enabled:
                self._sm.active(1)
        finally:
            enable_irq(irq_state)

    def stop(self):
        irq_state = disable_irq()
        try:
            self._off(1)
        finally:
            enable_irq(irq_state)

    def is_synchronized(self):
        return (self._enabled and self._sync
                and ticks_diff(ticks_us(), self._last_us) < self._timeout)

    def get_frequency(self):
        irq_state = disable_irq()
        try:
            period = self._high_us + self._low_us if self.is_synchronized() else 0
        finally:
            enable_irq(irq_state)
        return 1000000.0 / period if period else None

    def get_status(self):
        # Copiar a lista preasignada fuera de seccion critica.
        values = [0] * 21
        irq_state = disable_irq()
        try:
            values[19] = self._requested_mode
            values[20] = self._active_mode
            values[0] = self._enabled
            values[1] = self.is_synchronized()
            values[2] = self._fault
            values[3] = self._requested
            values[4] = self._active
            values[5] = self._position
            values[6] = self._raw_edges
            values[7] = self._accepted
            values[8] = self._rejected
            values[9] = self._losses
            values[10] = self._timing_errors
            values[11] = self._windows
            values[12] = self._programmed
            values[13] = self._high_us
            values[14] = self._low_us
            values[15] = self._output.value()
            values[16] = self._valid_run
            values[17] = self._target
            values[18] = ticks_diff(ticks_us(), self._last_us)
        finally:
            enable_irq(irq_state)
        return {
            "enabled": values[0], "synchronized": values[1],
            "fault": _FAULT_NAMES[values[2]], "requested_cycles": values[3],
            "active_cycles": values[4], "inactive_cycles": self._window - values[4],
            "cycle_index": values[5], "raw_edges": values[6],
            "accepted_edges": values[7], "rejected_edges": values[8],
            "sync_losses": values[9], "timing_errors": values[10],
            "windows_programmed": values[11], "cycles_programmed": values[12],
            "high_half_us": values[13], "low_half_us": values[14],
            "mean_half_period_us": (values[13] + values[14]) / 2.0,
            "frequency_hz": 1000000.0 / (values[13] + values[14]) if values[1] else None,
            "output_high": bool(values[15]), "valid_run": values[16],
            "next_target": values[17], "last_edge_age_us": values[18],
            "power_percent": values[3] * 100.0 / self._window,
            "algorithm": "constant" if values[20] == 0 else "bresenham",
            "requested_mode": "constant" if values[19] == 0 else "variable",
            "active_mode": "constant" if values[20] == 0 else "variable",
            "cycle_pattern": ([1 if i < values[4] and values[0] else 0 for i in range(60)]
                              if values[20] == 0 else bresenham_pattern(values[4] if values[0] else 0)),
            "conducted_cycles": None, "counter_modulus": _COUNTER_MASK + 1,
        }

    def close(self):
        self.stop()
        self._zc.irq(handler=None)
        if self._stop_pin is not None:
            self._stop_pin.irq(handler=None)
        self._sm.irq(handler=None)
        self._fault = 7
        self._closed = True


# Fuente: config_horno.py
"""GPIO confirmadas por el usuario; STOP fisico pendiente."""
ZC_PIN = 8
SSR_PIN = 9
FAN_PIN = 10  # Reservado. Este proyecto no cambia el control del ventilador.
PT100_PIN = 27
STOP_PIN = None
CICLOS_RESISTENCIAS = 0
ANTICIPACION_US = 500  # Valor INICIAL: ajustar con osciloscopio y SSR real.
TIMEOUT_US = 25000
PIO_SM = 8  # PIO2/SM0 del RP2350; reservar para este modulo (separado del Wi-Fi).


def crear_controlador():

    return BurstFireController(
        zero_cross_pin=ZC_PIN, output_pin=SSR_PIN,
        advance_us=ANTICIPACION_US, timeout_us=TIMEOUT_US,
        state_machine=PIO_SM, stop_pin=STOP_PIN)


# Fuente: config_web.py
"""Red local y servidor Web. Datos de red conservados del programa PT100."""
SSID = "LCT"
CLAVE = "7773180940"
IP_SENSORWATTS = "192.168.1.211"  # Ejemplo: "192.168.1.50"

WEB_PORT = 80
SENSORWATTS_PORT = 80
SENSORWATTS_PATH = "/readings"
SENSORWATTS_PERIOD_MS = 1000
SENSORWATTS_TIMEOUT_MS = 1500
SENSORWATTS_STALE_MS = 3500
SENSORWATTS_FIELDS = {"voltage_v": "voltaje", "current_a": "corriente", "power_w": "potencia"}
WEB_REQUEST_TIMEOUT_MS = 2500
WEB_MAX_CLIENTS = 4


# Fuente: pt100.py
"""PT100: calculos lineal y CVD sobre una muestra cada 100 ms; alfa 0.8."""
from machine import ADC, Pin
from math import sqrt

VREF = 3.3
ADC_MAX = 65535
I_MA = 0.95
R0 = 100.0
ALPHA_PT = 0.00385
A_PT = 3.9083e-3
B_PT = -5.775e-7
ALFA_FILTRO = 0.8
PERIODO_MS = 100
GANANCIA = 14.44


def leer_temperatura(raw, ganancia, temp_anterior):
    v_out = raw  * VREF / ADC_MAX
    v_rtd = v_out / ganancia
    resistencia = v_rtd * 1000 / I_MA
    temp = (resistencia - R0) / (ALPHA_PT * R0)
    if temp_anterior is None:
        temp_anterior = temp
    temp_filt = ALFA_FILTRO * temp + (1 - ALFA_FILTRO) * temp_anterior
    return resistencia, temp, temp_filt


def leer_temperatura_cvd(resistencia, temp_anterior):
    # Rama CVD para T >= 0 C. Fuera de dominio, solo se invalida CVD.
    x = resistencia / R0 - 1.0
    discriminante = A_PT * A_PT + 4.0 * B_PT * x
    if x < 0 or discriminante < 0:
        return None, None
    temp = 2.0 * x / (A_PT + sqrt(discriminante))
    if temp_anterior is None:
        temp_anterior = temp
    temp_filt = ALFA_FILTRO * temp + (1 - ALFA_FILTRO) * temp_anterior
    return temp, temp_filt


class PT100Reader:
    def __init__(self, pin=27):
        self.adc = ADC(Pin(pin))
        self.ganancia = GANANCIA
        self.temp_filt = None
        self.temp_cvd_filt = None

    def read(self):
        raw = self.adc.read_u16()
        volts = raw * VREF / ADC_MAX
        if 0 < raw < ADC_MAX:
            resistencia, temp, self.temp_filt = leer_temperatura(
                raw, self.ganancia, self.temp_filt
            )
            temp_cvd, self.temp_cvd_filt = leer_temperatura_cvd(
                resistencia, self.temp_cvd_filt
            )
            return {"valid": True, "raw": raw, "volts": volts,
                    "resistance_ohm": resistencia, "temperature_c": temp,
                    "filtered_c": self.temp_filt,
                    "cvd_valid": temp_cvd is not None,
                    "cvd_temperature_c": temp_cvd,
                    "cvd_filtered_c": self.temp_cvd_filt}
        self.temp_filt = None
        self.temp_cvd_filt = None
        return {"valid": False, "raw": raw, "volts": volts,
                "resistance_ohm": None, "temperature_c": None,
                "filtered_c": None, "cvd_valid": False,
                "cvd_temperature_c": None, "cvd_filtered_c": None}


# Fuente: http_pico.py
"""HTTP/1.1 pequeno para asyncio, con limites y sin dependencias externas."""
import asyncio


class HTTPError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        super().__init__(message)


async def read_head(reader, limit=4096):
    data = bytearray()
    while True:
        split = data.find(b"\r\n\r\n")
        if split >= 0:
            if split + 4 > limit:
                raise HTTPError(431, "Cabeceras demasiado grandes")
            head = bytes(data[:split]).decode("utf-8")
            lines = head.split("\r\n")
            headers = {}
            for line in lines[1:]:
                if ":" not in line:
                    raise HTTPError(400, "Cabecera invalida")
                key, value = line.split(":", 1)
                key = key.strip().lower()
                if key in headers and key in ("content-length", "transfer-encoding", "host"):
                    raise HTTPError(400, "Cabecera duplicada")
                headers[key] = value.strip()
            return lines[0], headers, bytes(data[split + 4:])
        if len(data) >= limit:
            raise HTTPError(431, "Cabeceras demasiado grandes")
        chunk = await reader.read(min(256, limit + 4 - len(data)))
        if not chunk:
            raise HTTPError(400, "Conexion incompleta")
        data.extend(chunk)


class _BufferedBody:
    def __init__(self, reader, initial):
        self.reader = reader
        self.buffer = bytearray(initial)

    async def exact(self, size):
        while len(self.buffer) < size:
            chunk = await self.reader.read(min(512, size - len(self.buffer)))
            if not chunk:
                raise HTTPError(400, "Cuerpo HTTP incompleto")
            self.buffer.extend(chunk)
        result = bytes(self.buffer[:size])
        # MicroPython bytearray no admite del buffer[:n].
        self.buffer = self.buffer[size:]
        return result

    async def line(self, limit=1024):
        while True:
            split = self.buffer.find(b"\r\n")
            if split >= 0:
                if split > limit:
                    raise HTTPError(400, "Linea HTTP demasiado grande")
                result = bytes(self.buffer[:split])
                self.buffer = self.buffer[split + 2:]
                return result
            if len(self.buffer) > limit:
                raise HTTPError(400, "Linea HTTP demasiado grande")
            chunk = await self.reader.read(128)
            if not chunk:
                raise HTTPError(400, "Linea HTTP incompleta")
            self.buffer.extend(chunk)


async def read_body(reader, headers, initial=b"", limit=16384,
                    allow_eof=True, allow_chunked=True):
    transfer = headers.get("transfer-encoding", "").lower()
    if transfer:
        if not allow_chunked or transfer != "chunked" or "content-length" in headers:
            raise HTTPError(400, "Transferencia HTTP no admitida")
        stream = _BufferedBody(reader, initial)
        result = bytearray()
        while True:
            line = await stream.line()
            try:
                size = int(line.split(b";", 1)[0], 16)
            except ValueError:
                raise HTTPError(400, "Tamano de bloque invalido")
            if size < 0 or size + len(result) > limit:
                raise HTTPError(413, "Respuesta demasiado grande")
            if size == 0:
                trailer_size = 0
                while True:
                    trailer = await stream.line()
                    trailer_size += len(trailer) + 2
                    if trailer_size > 2048:
                        raise HTTPError(431, "Trailers demasiado grandes")
                    if not trailer:
                        return bytes(result)
            result.extend(await stream.exact(size))
            if await stream.exact(2) != b"\r\n":
                raise HTTPError(400, "Bloque HTTP invalido")
    if "content-length" in headers:
        raw_size = headers["content-length"]
        if not raw_size.isdigit():
            raise HTTPError(400, "Content-Length invalido")
        size = int(raw_size)
        if size > limit:
            raise HTTPError(413, "Cuerpo demasiado grande")
        return await _BufferedBody(reader, initial).exact(size)
    if not allow_eof:
        if initial:
            raise HTTPError(411, "Falta Content-Length")
        return b""
    result = bytearray(initial)
    while len(result) <= limit:
        chunk = await reader.read(min(512, limit + 1 - len(result)))
        if not chunk:
            return bytes(result)
        result.extend(chunk)
    raise HTTPError(413, "Respuesta demasiado grande")


async def close_stream(writer):
    if writer is None:
        return
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 0.3)
    except (OSError, asyncio.TimeoutError):
        pass


async def send_response(writer, status, content_type, body):
    if isinstance(body, str):
        body = body.encode("utf-8")
    names = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
             405: "Method Not Allowed", 409: "Conflict", 411: "Length Required",
             413: "Payload Too Large", 415: "Unsupported Media Type",
             431: "Request Header Fields Too Large", 500: "Internal Server Error",
             503: "Service Unavailable"}
    head = ("HTTP/1.1 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\n"
            "Cache-Control: no-store\r\nConnection: close\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'\r\n\r\n"
            ).format(status, names.get(status, "Error"), content_type, len(body))
    writer.write(head.encode("utf-8"))
    for offset in range(0, len(body), 1024):
        writer.write(body[offset:offset + 1024])
        await writer.drain()


# Fuente: sensorwatts.py
"""GET /readings de SensorWatts por asyncio; medidas reales, sin P=V*I."""
import asyncio
import json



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
        reader, writer = await asyncio.open_connection(host, port)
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


# Fuente: web_ui.py
# Generado desde web/index.html; no editar manualmente.
PAGE = '<!doctype html>\n<html lang="es">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="color-scheme" content="dark">\n<title>Control del horno · V3</title>\n<style>\n:root{color-scheme:dark;--bg:#191919;--card:#343434;--line:#4a4a4a;--muted:#bcbcbc;--text:#f6f6f6;--green:#11bb55;--red:#ff827b}\n*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.45 Arial,Helvetica,sans-serif}button,input{font:inherit}button{cursor:pointer}button:disabled{opacity:.45;cursor:not-allowed}.shell{width:min(1120px,100%);margin:auto;padding:38px 28px 28px}header{display:flex;align-items:center;justify-content:space-between;gap:20px;margin-bottom:28px}h1{font-size:30px;line-height:1.2;letter-spacing:-.7px;margin:0 0 7px}header p{margin:0;color:var(--muted)}.connection{text-align:right;font-size:14px;color:var(--muted)}.badge{display:inline-flex;align-items:center;gap:8px;border:1px solid #555;border-radius:25px;padding:7px 13px;color:#eee;font-size:14px;font-weight:600;margin-bottom:6px}.badge::before{content:"";width:7px;height:7px;border-radius:50%;background:#aaa}.badge.running{color:#65df94;border-color:#3b8055}.badge.running::before{background:var(--green)}.badge.error{color:#ffb5ae;border-color:#9d5550}.badge.error::before{background:var(--red)}.preview{padding:10px 16px;margin-bottom:18px;background:#483e26;border:1px solid #827044;border-radius:12px;color:#f2dba5}.hidden{display:none!important}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin-bottom:22px}.metric,.card{background:var(--card);border:1px solid var(--line);border-radius:22px}.metric{padding:22px 20px}.metric-head{display:flex;gap:8px;align-items:center;color:var(--muted);font-size:16px;white-space:nowrap}.metric-head svg{width:19px;height:19px;stroke:var(--green);fill:none;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex:none}.metric-value{font-size:36px;line-height:1.25;font-weight:700;letter-spacing:-1.1px;margin-top:13px;white-space:nowrap}.unit{font-size:19px;font-weight:400;letter-spacing:0;color:var(--muted);margin-left:5px}.metric-note{font-size:14px;color:var(--muted);margin-top:8px;min-height:20px}.card{padding:24px;margin-bottom:22px}.control-top{display:flex;justify-content:space-between;gap:16px;margin-bottom:17px}.label{color:var(--muted);font-size:18px}.requested{font-size:48px;font-weight:700;letter-spacing:-1.5px;line-height:1.16;margin-top:3px}.nominal{text-align:right}.nominal-value{font-size:46px;line-height:1.2;letter-spacing:-1px;font-weight:700;color:var(--green);margin-top:3px}.slider-wrap{padding:1px 0 0}input[type=range]{appearance:none;-webkit-appearance:none;width:100%;height:32px;background:#444;border-radius:30px;margin:0;cursor:pointer;display:block}input[type=range]::-webkit-slider-thumb{appearance:none;-webkit-appearance:none;width:28px;height:28px;border:0;border-radius:50%;background:white;box-shadow:0 1px 5px #0003}input[type=range]::-moz-range-thumb{width:28px;height:28px;border:0;border-radius:50%;background:white}input[type=range]:focus-visible{outline:2px solid var(--green);outline-offset:5px}.ticks{display:flex;justify-content:space-between;font-size:14px;color:#f5f5f5;margin:10px 8px 0}.control-bottom{border-top:1px solid var(--line);margin-top:21px;padding-top:18px;display:flex;justify-content:space-between;align-items:center;gap:20px}.control-help{color:var(--muted);font-size:14px;max-width:560px}.control-help strong{color:#eee;font-weight:500}.buttons{display:flex;gap:10px;flex:none}.button{border:1px solid transparent;border-radius:11px;padding:11px 24px;font-size:16px;font-weight:700;min-width:115px}.start{color:#fff;background:#139a49;border-color:#139a49}.start:hover:not(:disabled){background:#16ae53}.stop{color:#ffada6;background:#433331;border-color:#96534d}.stop:hover:not(:disabled){background:#533733}h2{font-size:24px;line-height:1.25;margin:0 0 11px;letter-spacing:-.3px}.cycle-description{font-size:14px;color:var(--muted);margin-bottom:23px}.bars{display:grid;grid-template-columns:repeat(60,minmax(0,1fr));gap:3px;height:53px;position:relative;margin:0 24px}.bars::after{content:"";height:2px;position:absolute;left:0;right:0;top:63%;background:#aeb4b52a;pointer-events:none}.bar{background:#51565a;border-radius:1px}.bar.on{background:#12aa4e}.timeline{display:flex;justify-content:space-between;font-size:16px;color:var(--muted);margin-top:29px}.divider{border:0;border-top:1px solid var(--line);margin:25px 0}.timing-grid{display:grid;grid-template-columns:1fr 1fr;gap:23px 45px}.timing-label{color:var(--muted);font-size:18px;margin-bottom:10px}.timing-value{font-size:36px;font-weight:700;letter-spacing:-.8px;line-height:1.15}.timing-value.on{color:var(--green)}.timing-value.small{font-size:30px}.footer{display:flex;justify-content:space-between;gap:20px;color:var(--muted);font-size:14px;padding:0 3px}.notice{color:#ffd3a0;min-height:22px;margin-top:14px;font-size:14px}.muted{color:var(--muted)}\n.electrical{grid-template-columns:repeat(3,minmax(0,1fr))}.comparison{margin:-8px 0 22px;font-size:14px}\n@media(max-width:850px){.metrics{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.metric{padding:18px 14px}.metric-head{font-size:14px}.metric-value{font-size:29px}.unit{font-size:16px}.control-bottom{align-items:flex-start;flex-direction:column}.buttons{align-self:stretch}.button{flex:1}.bars{margin:0;gap:2px}.shell{padding:28px 20px}.requested{font-size:42px}.nominal-value{font-size:40px}}\n@media(max-width:560px){header{gap:12px}header>div:first-child{min-width:0}.connection{flex:0 0 112px;max-width:112px;font-size:13px}.metric-head{white-space:normal;align-items:flex-start;min-height:36px;line-height:1.3}.shell{padding:24px 14px}header{align-items:flex-start;margin-bottom:20px}h1{font-size:25px}header p{font-size:14px;max-width:185px}.connection{max-width:130px}.badge{font-size:13px;padding:6px 10px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-bottom:16px}.metric{padding:17px 15px;border-radius:17px}.metric-value{font-size:32px}.metric-head{font-size:14px}.card{padding:20px 17px;border-radius:18px;margin-bottom:16px}.label{font-size:16px}.requested{font-size:37px}.nominal-value{font-size:34px}.control-top{gap:10px}.bars{gap:1px;height:45px}.timeline{margin-top:20px;font-size:14px}h2{font-size:21px}.timing-label{font-size:15px}.timing-value{font-size:28px}.timing-value.small{font-size:26px}.timing-grid{gap:22px 20px}.footer{flex-direction:column;gap:7px}.button{padding:12px 17px}.divider{margin:22px 0}}\n.mode-control{margin:0 0 24px}.mode-control label{display:block;color:var(--muted);margin-bottom:8px}.mode-control select{width:100%;font:inherit;color:#fff;background:#444;border:1px solid #666;border-radius:10px;padding:12px;min-height:46px}.mode-control select:focus-visible{outline:2px solid var(--green)}#modeDescription{font-size:14px;margin-top:8px}</style>\n</head>\n<body>\n<main class="shell">\n<header><div><h1>Control del horno · V3</h1><p>Control de ciclos seleccionable</p></div><div class="connection"><div id="statusBadge" class="badge">Conectando</div><div id="mainsStatus">Esperando estado de la Pico</div></div></header>\n<div id="previewBanner" class="preview hidden">Vista previa · datos simulados. Esta página no controla la Pico.</div>\n<section class="metrics" aria-label="Comparación de temperaturas PT100">\n<article class="metric"><div class="metric-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0Z"/><path d="M12 9v8"/></svg>Actual · filtrada</div><div class="metric-value"><span id="temperature">--</span><span class="unit">°C</span></div><div id="temperatureNote" class="metric-note">Lineal · alfa 0.8</div></article>\n<article class="metric"><div class="metric-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0Z"/><path d="M12 9v8"/></svg>CVD · filtrada</div><div class="metric-value"><span id="temperatureCvd">--</span><span class="unit">°C</span></div><div id="temperatureCvdNote" class="metric-note">CVD ≥ 0 °C · alfa 0.8</div></article>\n<article class="metric"><div class="metric-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0Z"/><path d="M12 9v8"/></svg>Actual · sin filtrar</div><div class="metric-value"><span id="temperatureRaw">--</span><span class="unit">°C</span></div><div id="temperatureRawNote" class="metric-note">Lineal · referencia</div></article>\n<article class="metric"><div class="metric-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0Z"/><path d="M12 9v8"/></svg>CVD · sin filtrar</div><div class="metric-value"><span id="temperatureCvdRaw">--</span><span class="unit">°C</span></div><div id="temperatureCvdRawNote" class="metric-note">CVD ≥ 0 °C · referencia</div></article>\n</section>\n<p id="temperatureComparison" class="comparison muted" role="status">Comparación de la misma muestra PT100 · esperando lectura</p>\n<p class="comparison muted">ADC raw (GP27): <strong id="adcRaw">--</strong> / 65535 · misma muestra de las temperaturas</p>\n<section class="metrics electrical" aria-label="Mediciones SensorWatts">\n<article class="metric"><div class="metric-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12c3-12 6 12 9 0s6 12 9 0"/></svg>Voltaje</div><div class="metric-value"><span id="voltage">--</span><span class="unit">V</span></div><div class="metric-note sw-note">SensorWatts · sin datos</div></article>\n<article class="metric"><div class="metric-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m10 3-5 10h6l-1 8 9-12h-7l2-6"/></svg>Corriente</div><div class="metric-value"><span id="current">--</span><span class="unit">A</span></div><div class="metric-note sw-note">SensorWatts · sin datos</div></article>\n<article class="metric"><div class="metric-head"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v9m-5-6a8 8 0 1 0 10 0"/></svg>Potencia</div><div class="metric-value"><span id="power">--</span><span class="unit">W</span></div><div class="metric-note sw-note">SensorWatts · sin datos</div></article>\n</section>\n<section class="card" aria-label="Control de ciclos">\n<div class="control-top"><div><label class="label" for="cycles">Ciclos solicitados</label><div id="requested" class="requested">0 / 60</div></div><div class="nominal"><div class="label">Potencia nominal</div><div id="nominal" class="nominal-value">0.00 %</div></div></div>\n<div class="mode-control"><label for="mode">Modo de control</label><select id="mode" disabled><option value="constant">Tiempo Constante</option><option value="variable">Tiempo Variable</option></select><div id="modeDescription" class="muted">Ciclos encendidos juntos al inicio de la ventana.</div></div><div class="slider-wrap"><input id="cycles" type="range" min="0" max="60" step="1" value="0" disabled aria-describedby="sliderHelp" aria-valuetext="0 ciclos de 60"><div class="ticks" aria-hidden="true"><span>0</span><span>15</span><span>30</span><span>45</span><span>60</span></div></div>\n<div class="control-bottom"><div id="sliderHelp" class="control-help"><strong id="windowState">Esperando estado de la Pico.</strong><br>Los cambios se aplican al inicio de la siguiente ventana. Seleccionar 0 detiene inmediatamente la salida.</div><div class="buttons"><button id="start" class="button start" disabled>Iniciar</button><button id="stop" class="button stop">Detener</button></div></div>\n<div id="notice" class="notice" role="status" aria-live="polite"></div>\n</section>\n<section class="card" aria-labelledby="cyclesTitle"><h2 id="cyclesTitle">Ciclos programados para la carga</h2><div class="cycle-description">Ventana nominal de 60 ciclos a 60 Hz · La barra muestra el programa del modo activo.</div><div id="bars" class="bars" role="img" aria-label="Esperando programa de ciclos"></div><div class="timeline" aria-hidden="true"><span>0 ms</span><span>500 ms</span><span>1000 ms</span></div><hr class="divider"><div class="timing-grid"><div><div class="timing-label">Tiempo ON total nominal</div><div id="onTime" class="timing-value on">-- ms</div></div><div><div class="timing-label">Tiempo OFF total nominal</div><div id="offTime" class="timing-value">-- ms</div></div><div><div class="timing-label">Semiciclos activos</div><div id="activeHalf" class="timing-value small">--</div></div><div><div class="timing-label">Semiciclos inactivos</div><div id="inactiveHalf" class="timing-value small">--</div></div></div></section>\n<section class="card"><h2>Registro de mediciones</h2><p id="logStatus" class="muted">Abriendo IndexedDB…</p><button id="downloadCsv" class="button start">Descargar CSV</button><p class="muted" style="font-size:14px">Registro en este navegador solo cuando cambia Tiempo de SensorWatts. Detener descarga automáticamente el CSV. Cada inicio borra el registro anterior y crea uno nuevo. Mantén esta página abierta para registrar; los datos guardados permanecen en este navegador.</p></section>\n<footer class="footer"><span id="sensorStatus">SensorWatts: esperando primera lectura</span><span id="deviceStatus">GP9 · control de resistencias</span></footer>\n</main>\n<script>\n\'use strict\';\nclass BrowserMeasurementLog {\n constructor({status,getSnapshot,onFailure}){\n  this.name=\'horno_registro_v3\';this.show=status;this.getSnapshot=getSnapshot;this.onFailure=onFailure;\n  this.db=null;this.ready=false;this.active=false;this.rows=0;this.meta=null;this.timer=null;this.busy=false;\n  this.generation=0;this.writes=Promise.resolve();this.baseElapsed=0;this.anchor=0;this.resumePending=false;this.lastKey=null;\n  this.initialized=this.init();\n }\n async open(){\n  if(this.db)return this.db;\n  this.db=await new Promise((resolve,reject)=>{\n   const req=indexedDB.open(this.name,1);\n   req.onupgradeneeded=()=>{const db=req.result;if(!db.objectStoreNames.contains(\'mediciones\'))db.createObjectStore(\'mediciones\',{keyPath:\'id\',autoIncrement:true});if(!db.objectStoreNames.contains(\'meta\'))db.createObjectStore(\'meta\');};\n   req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);\n   req.onblocked=()=>this.show(\'Cierra otras pestañas del panel para abrir el registro.\');\n  });\n  this.db.onversionchange=()=>{this.freeze();this.db.close();this.db=null;this.ready=false;this.show(\'Registro reemplazado desde otra pestaña. Recarga esta página.\');};\n  return this.db;\n }\n async tx(store,mode,action){\n  const db=await this.open();\n  return new Promise((resolve,reject)=>{const tx=db.transaction(store,mode);let value;const req=action(tx.objectStore(store));req.onsuccess=()=>value=req.result;tx.oncomplete=()=>resolve(value);tx.onerror=()=>reject(tx.error||req.error);tx.onabort=()=>reject(tx.error||new Error(\'Transacción cancelada\'));});\n }\n async init(){\n  try{\n   if(!window.indexedDB)throw new Error(\'Este navegador no permite IndexedDB\');\n   await this.open();this.rows=await this.tx(\'mediciones\',\'readonly\',s=>s.count());this.meta=await this.tx(\'meta\',\'readonly\',s=>s.get(\'session\'));\n   if(this.meta){this.baseElapsed=this.meta.active?Math.max(this.meta.lastElapsed||0,Date.now()-this.meta.startedAt):(this.meta.lastElapsed||0);this.anchor=performance.now();this.resumePending=Boolean(this.meta.active);}\n   this.lastKey=this.meta&&this.meta.lastKey||null;this.ready=true;this.updateStatus();return true;\n  }catch(error){this.show(\'Almacenamiento no disponible: \'+error.message);return false;}\n }\n elapsed(){return this.active?this.baseElapsed+performance.now()-this.anchor:this.baseElapsed;}\n updateStatus(){this.show((this.active?\'Registrando en este navegador\':this.resumePending?\'Comprobando registro anterior\':\'Registro detenido\')+\' · \'+this.rows+\' filas · \'+(Math.max(0,this.elapsed())/1000).toFixed(1)+\' s\');}\n freeze(){if(this.active)this.baseElapsed=this.elapsed();this.active=false;this.resumePending=false;this.generation++;clearTimeout(this.timer);this.timer=null;this.updateStatus();}\n async prepare(){\n  if(!await this.initialized||!this.ready)throw new Error(\'No se puede iniciar sin almacenamiento IndexedDB disponible\');\n  this.freeze();await this.writes;\n  const count=await this.tx(\'mediciones\',\'readonly\',s=>s.count());\n  if(count>0){\n   this.db.close();this.db=null;\n   await new Promise((resolve,reject)=>{const req=indexedDB.deleteDatabase(this.name);req.onsuccess=()=>resolve();req.onerror=()=>reject(req.error);req.onblocked=()=>this.show(\'Cierra otras pestañas del panel para borrar el registro anterior.\');});\n   await this.open();\n  }\n  this.rows=0;this.baseElapsed=0;this.resumePending=false;\n  this.meta={startedAt:Date.now(),lastElapsed:0,active:false,serverSession:null};\n  await this.tx(\'meta\',\'readwrite\',s=>s.put(this.meta,\'session\'));this.updateStatus();\n }\n async begin(serverSession){\n  const token=this.generation;\n  const initial=await this.getSnapshot();\n  this.lastKey=initial?initial.session+":"+initial.measurement_id:null;\n  this.meta={startedAt:Date.now(),lastElapsed:0,active:true,serverSession,lastKey:this.lastKey};\n  await this.tx(\'meta\',\'readwrite\',s=>s.put(this.meta,\'session\'));\n  if(token!==this.generation)return;\n  this.baseElapsed=0;this.anchor=performance.now();this.active=true;this.generation++;this.updateStatus();\n }\n observe(snapshot){\n  if(!this.ready)return;\n  if(this.resumePending){\n   this.resumePending=false;\n   if(snapshot.control.enabled&&this.meta.serverSession===snapshot.session){this.active=true;this.generation++;this.anchor=performance.now();}\n   else {this.freeze();this.finish(false).catch(error=>this.show(error.message));}\n  }\n  if(this.active&&(!snapshot.control.enabled||this.meta.serverSession!==snapshot.session)){\n   this.freeze();this.finish(false).catch(error=>this.show(error.message));\n  }\n  if(this.active&&snapshot.sensorwatts.valid){this.capture(this.generation,snapshot);}\n }\n async capture(token,snapshot){\n  if(!this.active||token!==this.generation)return;\n  if(!snapshot||!snapshot.sensorwatts.valid||!snapshot.measurement_id)return;\n  const key=snapshot.session+":"+snapshot.measurement_id;\n  if(key===this.lastKey)return;\n  this.lastKey=key;\n  const elapsed=Math.round(this.elapsed()),c=snapshot&&snapshot.control,t=snapshot&&snapshot.temperature,w=snapshot&&snapshot.sensorwatts;\n  const row={sensorwatts_tiempo_s:w?w.time_s:null,tiempo_s:elapsed/1000,fecha_iso:new Date().toISOString(),temperatura_sin_filtrar_C:t&&t.valid?t.temperature_c:null,temperatura_C:t&&t.valid?t.filtered_c:null,\n   temperatura_cvd_C:t&&t.valid&&t.cvd_valid?t.cvd_filtered_c:null,temperatura_cvd_sin_filtrar_C:t&&t.valid&&t.cvd_valid?t.cvd_temperature_c:null,\n   voltaje_V:w&&w.valid?w.voltage_v:null,corriente_A:w&&w.valid?w.current_a:null,potencia_W:w&&w.valid?w.power_w:null,\n   ciclos_solicitados:c?c.requested_cycles:null,ciclos_programados:c?c.programmed_cycles:null,\n   modo:c?(c.active_mode===\'variable\'?\'Tiempo Variable\':\'Tiempo Constante\'):\'\',estado:snapshot?\'lectura\':\'sin_conexion\'};\n  this.writes=this.writes.then(async()=>{\n   const db=await this.open(),meta=Object.assign({},this.meta,{lastElapsed:elapsed,active:true,lastKey:key});\n   await new Promise((resolve,reject)=>{const tx=db.transaction([\'mediciones\',\'meta\'],\'readwrite\');tx.objectStore(\'mediciones\').add(row);tx.objectStore(\'meta\').put(meta,\'session\');tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error(\'No se pudo guardar la medición\'));});\n   this.rows++;this.meta=meta;this.updateStatus();\n  });\n  try{await this.writes;}\n  catch(error){this.freeze();this.show(\'No se pudo guardar: \'+error.message);this.onFailure(error);}\n }\n async finish(automaticDownload){\n  this.busy=true;\n  try{\n   this.freeze();\n   try{await this.writes;}catch(error){this.writes=Promise.resolve();}\n   if(this.meta){this.meta=Object.assign({},this.meta,{active:false,lastElapsed:Math.round(this.baseElapsed)});await this.tx(\'meta\',\'readwrite\',s=>s.put(this.meta,\'session\'));}\n   this.updateStatus();if(automaticDownload)await this.download();\n  }finally{this.busy=false;}\n }\n async download(){\n  if(!await this.initialized)throw new Error(\'IndexedDB no está disponible\');\n  await this.writes;\n  const db=await this.open(),parts=[\'\\ufefftiempo_s,fecha_iso,sensorwatts_tiempo_s,temperatura_C,temperatura_sin_filtrar_C,voltaje_V,corriente_A,potencia_W,ciclos_solicitados,ciclos_programados,modo,estado,temperatura_cvd_C,temperatura_cvd_sin_filtrar_C\\r\\n\'];\n  const fields=[\'tiempo_s\',\'fecha_iso\',\'sensorwatts_tiempo_s\',\'temperatura_C\',\'temperatura_sin_filtrar_C\',\'voltaje_V\',\'corriente_A\',\'potencia_W\',\'ciclos_solicitados\',\'ciclos_programados\',\'modo\',\'estado\',\'temperatura_cvd_C\',\'temperatura_cvd_sin_filtrar_C\'];\n  const cell=value=>value==null?\'\':(\'"\'+String(value).replace(/"/g,\'""\')+\'"\');\n  await new Promise((resolve,reject)=>{const tx=db.transaction(\'mediciones\',\'readonly\'),req=tx.objectStore(\'mediciones\').openCursor();req.onsuccess=()=>{const cursor=req.result;if(cursor){parts.push(fields.map(key=>cell(cursor.value[key])).join(\',\')+\'\\r\\n\');cursor.continue();}};tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error(\'No se pudo leer el registro\'));});\n  const blob=new Blob(parts,{type:\'text/csv;charset=utf-8\'}),url=URL.createObjectURL(blob),link=document.createElement(\'a\');\n  link.href=url;link.download=\'mediciones_horno.csv\';link.style.display=\'none\';document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);\n }\n}\n\n</script>\n<script>\n\'use strict\';\nconst $=id=>document.getElementById(id), slider=$(\'cycles\');\nconst bars=Array.from({length:60},()=>{const el=document.createElement(\'span\');el.className=\'bar\';el.setAttribute(\'aria-hidden\',\'true\');$(\'bars\').appendChild(el);return el;});\nlet state=null,connected=false,desired=0,pending=null,cycleBusy=false,timer=null,editing=false,epoch=0,starting=false,modeBusy=false,logBusy=false,lastSnapshotAt=0;\nconst delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));\nfunction requested(n){desired=n;slider.value=String(n);$(\'requested\').textContent=n+\' / 60\';$(\'nominal\').textContent=(n*100/60).toFixed(2)+\' %\';slider.setAttribute(\'aria-valuetext\',n+\' ciclos de 60\');}\nfunction number(id,value,digits){$(id).textContent=typeof value===\'number\'&&Number.isFinite(value)?value.toFixed(digits):\'--\';}\nfunction notice(text){$(\'notice\').textContent=text;}\nfunction render(s){\n if(!s||!s.control)return;\n if(state&&s.session===state.session&&s.control_revision<state.control_revision)return;\n if(state&&s.session!==state.session){epoch++;pending=null;clearTimeout(timer);notice(\'La Pico se reinició. Revisa los ciclos antes de iniciar.\');}\n state=s;connected=true;slider.disabled=modeBusy;\n $(\'mode\').disabled=modeBusy||cycleBusy||starting||pending!==null;\n if(!modeBusy)$(\'mode\').value=cMode(s.control.requested_mode);\n $(\'modeDescription\').textContent=s.control.requested_mode===\'variable\'?\'Bresenham: ciclos repartidos en la ventana de 60.\':\'Ciclos encendidos juntos al inicio de la ventana.\';\n const c=s.control,t=s.temperature,w=s.sensorwatts;\n\n if(!editing&&!cycleBusy&&pending===null&&!starting)requested(c.requested_cycles);\n const running=c.enabled&&c.synchronized,acquiring=c.enabled&&!c.synchronized;\n const fault=!c.enabled&&![\'STOP\',\'ZERO_REQUEST\',\'NONE\'].includes(c.fault);\n const badge=$(\'statusBadge\');badge.textContent=running?\'En marcha\':acquiring?\'Sincronizando\':fault?\'Control detenido\':\'Detenido\';badge.className=\'badge\'+(running?\' running\':fault?\' error\':\'\');\n $(\'mainsStatus\').textContent=c.frequency_hz?\'Red \'+c.frequency_hz.toFixed(2)+\' Hz\':acquiring?\'Adquiriendo cruces por cero\':fault?\'Revisar señal de cruce por cero\':\'Listo para iniciar\';\n $(\'previewBanner\').classList.toggle(\'hidden\',!s.preview);\n $(\'start\').disabled=starting||modeBusy||c.enabled||desired===0||logBusy||browserLog.busy||!browserLog.ready;\n const cvdValid=t.valid&&t.cvd_valid;\n number(\'adcRaw\',t.raw,0);\n number(\'temperatureRaw\',t.valid?t.temperature_c:null,1);number(\'temperature\',t.valid?t.filtered_c:null,1);$(\'temperatureNote\').textContent=t.valid?\'Lineal · alfa 0.8\':\'PT100 · sin lectura válida\';\n number(\'temperatureCvdRaw\',cvdValid?t.cvd_temperature_c:null,1);number(\'temperatureCvd\',cvdValid?t.cvd_filtered_c:null,1);\n $(\'temperatureCvdNote\').textContent=cvdValid?\'CVD ≥ 0 °C · alfa 0.8\':t.valid?\'CVD · fuera de rango (≥ 0 °C)\':\'PT100 · sin lectura válida\';\n $(\'temperatureCvdRawNote\').textContent=cvdValid?\'CVD ≥ 0 °C · referencia\':t.valid?\'CVD · fuera de rango (≥ 0 °C)\':\'PT100 · sin lectura válida\';\n const difference=cvdValid?t.cvd_filtered_c-t.filtered_c:null;\n $(\'temperatureComparison\').textContent=typeof difference===\'number\'&&Number.isFinite(difference)?\'Diferencia filtrada (CVD − actual): \'+(difference>0?\'+\':\'\')+difference.toFixed(2)+\' °C · misma muestra PT100\':t.valid?\'Comparación CVD disponible desde 0 °C.\':\'Comparación de la misma muestra PT100 · sin lectura válida\';\n number(\'voltage\',w.valid?w.voltage_v:null,2);number(\'current\',w.valid?w.current_a:null,2);number(\'power\',w.valid?w.power_w:null,2);\n document.querySelectorAll(\'.sw-note\').forEach(el=>el.textContent=w.valid?\'SensorWatts · actualizado\':\'SensorWatts · sin datos\');\n $(\'sensorStatus\').textContent=w.valid?\'SensorWatts: lectura actualizada\':\'SensorWatts: sin lectura actualizada\';\n $(\'deviceStatus\').textContent=\'GP9: \'+(c.output_high?\'HIGH\':\'LOW\')+\' · \'+(s.network.ip||\'Red local\');\n const n=c.programmed_cycles;bars.forEach((el,i)=>el.classList.toggle(\'on\',Boolean(c.cycle_pattern[i])));$(\'bars\').setAttribute(\'aria-label\',n+\' ciclos activos y \'+(60-n)+\' inactivos programados\');\n $(\'onTime\').textContent=c.on_ms.toFixed(2)+\' ms\';$(\'offTime\').textContent=c.off_ms.toFixed(2)+\' ms\';$(\'activeHalf\').textContent=c.active_half_cycles;$(\'inactiveHalf\').textContent=c.inactive_half_cycles;\n $(\'windowState\').textContent=(c.enabled&&c.requested_mode!==c.active_mode?\'Cambio de modo pendiente de la siguiente ventana. \':\'\')+(c.enabled?(c.requested_cycles!==c.active_cycles?\'Cambio pendiente · ventana en curso: \'+c.active_cycles+\'/60.\':\'Ventana en curso: \'+c.active_cycles+\'/60.\'):\'Salida detenida. Pulsa Iniciar para habilitar los ciclos.\');\n browserLog.observe(s);\n if(fault)notice(\'Control detenido por \'+c.fault+\'. Revisa la señal antes de pulsar Iniciar.\');\n}\nfunction offline(){connected=false;slider.disabled=true;$(\'mode\').disabled=true;$(\'start\').disabled=true;$(\'statusBadge\').className=\'badge error\';$(\'statusBadge\').textContent=\'Sin conexión\';$(\'mainsStatus\').textContent=\'Sin estado actualizado de la Pico\';[\'temperature\',\'temperatureRaw\',\'temperatureCvd\',\'temperatureCvdRaw\',\'adcRaw\',\'voltage\',\'current\',\'power\',\'activeHalf\',\'inactiveHalf\'].forEach(id=>$(id).textContent=\'--\');$(\'temperatureComparison\').textContent=\'Comparación PT100 · sin conexión\';[\'temperatureNote\',\'temperatureCvdNote\',\'temperatureCvdRawNote\'].forEach(id=>$(id).textContent=\'PT100 · sin lectura válida\');$(\'onTime\').textContent=\'-- ms\';$(\'offTime\').textContent=\'-- ms\';bars.forEach(el=>el.classList.remove(\'on\'));$(\'windowState\').textContent=\'No se puede confirmar el estado de la salida.\';$(\'sensorStatus\').textContent=\'Sin actualización de mediciones\';$(\'deviceStatus\').textContent=\'Estado de GP9 no disponible\';}\nasync function api(path,payload){\n const abort=new AbortController(),timeout=setTimeout(()=>abort.abort(),3000);\n try{\n  const response=await fetch(path,payload===undefined?{cache:\'no-store\',signal:abort.signal}:{method:\'POST\',headers:{\'Content-Type\':\'application/json\'},body:JSON.stringify(payload),cache:\'no-store\',signal:abort.signal});\n  if(response.status===204){connected=true;return state;}\n  const data=await response.json();\n  if(!response.ok||data.ok===false){if(data.state)render(data.state);throw new Error(data.error||\'La orden no fue aceptada\');}\n  lastSnapshotAt=Date.now();render(data);return data;\n }catch(error){if(error.name===\'AbortError\'||error instanceof TypeError){offline();throw new Error(\'Sin respuesta de la Pico. Revisa la conexión.\');}throw error;}\n finally{clearTimeout(timeout);}\n}\nconst browserLog=new BrowserMeasurementLog({\n status:text=>$(\'logStatus\').textContent=text,\n getSnapshot:async()=>connected?state:null,\n onFailure:error=>{notice(\'No se pudo guardar la medición: \'+error.message);stopControl(false);}\n});\nbrowserLog.initialized.then(()=>{if(state){browserLog.observe(state);render(state);}});\n$(\'downloadCsv\').addEventListener(\'click\',()=>browserLog.download().catch(error=>notice(\'No se pudo descargar: \'+error.message)));\nfunction cMode(value){return value===\'variable\'?\'variable\':\'constant\';}\n$(\'mode\').addEventListener(\'change\',async()=>{\n const selected=$(\'mode\').value,myEpoch=epoch;modeBusy=true;if(state)render(state);\n try{await api(\'/api/mode\',Object.assign(credentials(),{mode:selected}));if(myEpoch===epoch)notice(\'Modo recibido; se aplica en la siguiente ventana al estar en marcha.\');}\n catch(error){if(myEpoch===epoch)notice(error.message);}\n finally{modeBusy=false;if(state)render(state);}\n});\nfunction credentials(){if(!state)throw new Error(\'Esperando estado de la Pico\');return {session:state.session,revision:state.control_revision};}\nasync function flushCycles(){\n if(cycleBusy||pending===null||!connected)return;\n const n=pending;pending=null;cycleBusy=true;const myEpoch=epoch;\n try{await api(\'/api/cycles\',Object.assign(credentials(),{cycles:n}));if(myEpoch===epoch)notice(n===0?\'Salida detenida. Se requiere Iniciar para volver a habilitarla.\':\'Solicitud de \'+n+\'/60 recibida.\');}\n catch(error){if(myEpoch===epoch){pending=null;notice(error.message);}}\n finally{cycleBusy=false;if(pending!==null)flushCycles();else if(state&&!editing&&!starting)requested(state.control.requested_cycles);if(state)render(state);}\n}\nasync function stopControl(zero=false){\n epoch++;const myEpoch=epoch;pending=null;clearTimeout(timer);starting=false;logBusy=true;browserLog.freeze();$(\'start\').disabled=true;\n if(zero)requested(0);notice(\'Enviando parada...\');\n try{await api(zero?\'/api/cycles\':\'/api/stop\',zero?{cycles:0}:{});if(myEpoch===epoch)notice(\'Salida detenida. Se requiere Iniciar para volver a habilitarla.\');}\n catch(error){notice(error.message+\' No se pudo confirmar la parada.\');}\n finally{try{await browserLog.finish(true);}catch(error){notice(\'Parada enviada. No se pudo descargar automáticamente: \'+error.message+\'. Usa Descargar CSV.\');}finally{logBusy=false;if(state)render(state);}}\n}\nslider.addEventListener(\'pointerdown\',()=>editing=true);\nwindow.addEventListener(\'pointerup\',()=>{editing=false;});\nslider.addEventListener(\'blur\',()=>editing=false);\nslider.addEventListener(\'input\',()=>{const n=Number(slider.value);requested(n);notice(\'\');clearTimeout(timer);if(n===0){stopControl(true);return;}pending=n;$(\'start\').disabled=!connected||starting||(state&&state.control.enabled);timer=setTimeout(flushCycles,160);});\n$(\'stop\').addEventListener(\'click\',()=>stopControl(false));\n$(\'start\').addEventListener(\'click\',async()=>{\n if(starting||modeBusy||logBusy||browserLog.busy||!connected||desired===0)return;\n const myEpoch=epoch;starting=true;$(\'start\').disabled=true;clearTimeout(timer);notice(\'Preparando inicio...\');\n try{\n  while((cycleBusy||pending!==null)&&myEpoch===epoch){if(!cycleBusy)await flushCycles();else await delay(20);}\n  if(myEpoch!==epoch)return;\n  if(state.control.requested_cycles!==desired)await api(\'/api/cycles\',Object.assign(credentials(),{cycles:desired}));\n  if(myEpoch!==epoch)return;\n  await browserLog.prepare();\n  if(myEpoch!==epoch)return;\n  const started=await api(\'/api/start\',credentials());\n  if(myEpoch!==epoch)return;\n  await browserLog.begin(started.session);\n  if(myEpoch===epoch)notice(\'Control habilitado. Registro IndexedDB iniciado.\');\n }catch(error){if(myEpoch===epoch){try{await api(\'/api/stop\',{});}catch(ignore){}browserLog.freeze();try{await browserLog.finish(false);}catch(ignore){}notice(error.message);}}\n finally{starting=false;if(state&&connected)render(state);}\n});\nasync function poll(){try{await api(\'/api/status\'+(state&&state.update_token?\'?since=\'+state.update_token:\'\'));}catch(error){notice(error.message);}finally{setTimeout(poll,1000);}}\nrequested(0);poll();\n</script>\n</body>\n</html>\n'


# Fuente: web_horno.py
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


# Fuente: main_horno_web.py
"""Horno: Burst Fire GP9, PT100 GP27 y SensorWatts con servidor Web local.

Inicio siempre en STOP. GP10 sin cambios. No contiene PID.
"""
import asyncio
import network
from time import ticks_ms, ticks_add, ticks_diff










async def temperature_task(state, sensor):
    siguiente = ticks_ms()
    while True:
        reading = sensor.read()
        state.update_temperature(reading)
        print("PT100 raw =", reading["raw"])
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
                 asyncio.create_task(wifi_task(state, wlan))]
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

