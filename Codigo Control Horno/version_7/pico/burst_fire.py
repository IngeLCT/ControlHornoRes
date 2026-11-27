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

# CONT_POT!G5:H15 de 251126_TABLA_CONTROL_PID.xlsx, pasos 0,10,...100 %.
_VARIABLE_BLOCKS = ((0, 60), (1, 9), (1, 4), (3, 7), (4, 6), (1, 1),
                    (3, 2), (7, 3), (4, 1), (9, 1), (60, 0))


def burst_blocks(cycles, mode):
    if mode == "variable" and cycles % 6 == 0:
        return _VARIABLE_BLOCKS[cycles // 6]
    return cycles, 60 - cycles


def burst_pattern(cycles, mode):
    if mode == "constant":
        return [int(i < cycles) for i in range(60)]
    if cycles % 6:
        # Resolucion interna conservada para diagnosticos de bajo nivel.
        return bresenham_pattern(cycles)
    on, off = burst_blocks(cycles, mode)
    return [int(i % (on + off) < on) for i in range(60)]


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
        self._requested_fast = False
        self._requested_mode = 1  # Tiempo Variable al iniciar.
        self._active_mode = 1
        self._active = 0
        self._active_fast = False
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
        self._active_fast = False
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
            if position == 0 or self._requested_fast:
                # PID: usar la ultima orden antes de armar el proximo ciclo completo.
                # El acumulador conserva su fase al cambiar potencia y entre ventanas.
                self._active = self._requested
                self._active_mode = self._requested_mode
                self._active_fast = self._requested_fast
            if position == 0:
                self._windows = (self._windows + 1) & _COUNTER_MASK
                if not self._active_fast:
                    self._bresenham_error = self._window - self._active if self._active else 0
            self._position = position
            if self._active_mode == 0:
                self._target = 1 if position < self._active else 0
            elif not self._active_fast and self._active % 6 == 0:
                # Bloques ON/OFF exactos de la tabla; todos dividen 60 ciclos.
                block = _VARIABLE_BLOCKS[self._active // 6]
                self._target = 1 if position % (block[0] + block[1]) < block[0] else 0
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

    def set_cycles(self, n, stop_on_zero=True, *, next_cycle=False):
        if self._closed:
            raise RuntimeError("Controlador cerrado")
        if type(n) is not int or not 0 <= n <= self._window:
            raise ValueError("Ciclos: entero entre 0 y 60 (no bool/float)")
        irq_state = disable_irq()
        try:
            self._requested = n
            self._requested_fast = next_cycle
            if n == 0 and stop_on_zero:
                self._off(2)
        finally:
            enable_irq(irq_state)

    def get_cycles(self):
        return self._requested

    def set_power_percent(self, percent):
        if type(percent) is not int or not 0 <= percent <= 100 or percent % 10:
            raise ValueError("Porcentaje: entero de 0 a 100 en pasos de 10")
        self.set_cycles(percent * 60 // 100)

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
        values = [0] * 22
        irq_state = disable_irq()
        try:
            values[19] = self._requested_mode
            values[20] = self._active_mode
            values[21] = self._active_fast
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
        mode = "constant" if values[20] == 0 else "variable"
        programmed = values[4] if values[0] else 0
        block_on, block_off = burst_blocks(programmed, mode)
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
            "requested_percent": values[3] * 100.0 / self._window,
            "active_percent": programmed * 100.0 / self._window,
            "block_on_cycles": block_on, "block_off_cycles": block_off,
            "block_on_ms": block_on * 16.666, "block_off_ms": block_off * 16.666,
            "algorithm": "constant" if values[20] == 0 else "bresenham" if values[21] or values[4] % 6 else "table",
            "requested_mode": "constant" if values[19] == 0 else "variable",
            "active_mode": "constant" if values[20] == 0 else "variable",
            "cycle_pattern": bresenham_pattern(programmed) if values[21] else burst_pattern(programmed, mode),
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
