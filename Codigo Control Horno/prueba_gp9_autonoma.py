# GENERADO por generar_prueba_gp9.py. Editar las fuentes originales.
# Ejecutar con F5 en Thonny. Inicio en STOP; autoprueba con 0 ciclos.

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
        self._active = 0
        self._position = -1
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
                self._windows = (self._windows + 1) & _COUNTER_MASK
            self._position = position
            self._target = 1 if position < self._active else 0
            if self._send(self._target, self._low_us - self._advance, now):
                if self._target:
                    self._programmed = (self._programmed + 1) & _COUNTER_MASK
        else:
            self._send(self._target, 0, now)  # Heartbeat, conserva nivel.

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
        values = [0] * 19
        irq_state = disable_irq()
        try:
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
CICLOS_RESISTENCIAS = 30
ANTICIPACION_US = 500  # Valor INICIAL: ajustar con osciloscopio y SSR real.
TIMEOUT_US = 25000
PIO_SM = 8  # PIO2/SM0 del RP2350; reservar para este modulo (separado del Wi-Fi).


def crear_controlador():

    return BurstFireController(
        zero_cross_pin=ZC_PIN, output_pin=SSR_PIN,
        advance_us=ANTICIPACION_US, timeout_us=TIMEOUT_US,
        state_machine=PIO_SM, stop_pin=STOP_PIN)


# Fuente: consola_burst.py
"""Consola USB no bloqueante y diagnostico fuera de las ISR."""
import sys
import select
from time import ticks_ms, ticks_diff


class BurstConsole:
    def __init__(self, controller):
        self.controller = controller
        self.poller = select.poll()
        self.poller.register(sys.stdin, select.POLLIN)
        self.buffer = ""
        self.last_ms = ticks_ms()
        self.last_edges = controller.get_status()["raw_edges"]
        print("Ciclos 0..60 | START | STOP | STATUS | SALIR. Inicio en STOP.")

    def command(self, text):
        text = text.strip().upper()
        try:
            if text in ("STOP", "S"):
                self.controller.stop()
                print("STOP: salida LOW; se requiere START.")
            elif text == "START":
                self.controller.start()
                print("START: esperando sincronizacion.")
            elif text == "STATUS":
                self.print_status()
            elif text in ("SALIR", "EXIT"):
                self.controller.stop()
                return False
            elif text:
                cycles = int(text)
                self.controller.set_cycles(cycles)
                print("Solicitud: {}/60. {}".format(
                    cycles, "Nuevo START requerido." if cycles == 0
                    else "Se aplica en la siguiente ventana si esta habilitado."))
        except (ValueError, RuntimeError) as error:
            print("Comando rechazado:", error)
        return True

    def service(self):
        # Limitar trabajo por llamada, incluso si llegan datos continuamente.
        for _ in range(64):
            if not self.poller.poll(0):
                break
            char = sys.stdin.read(1)
            if not char:
                break
            if char in ("\n", "\r"):
                text = self.buffer
                self.buffer = ""
                if not self.command(text):
                    return False
            elif char in ("\b", "\x7f"):
                self.buffer = self.buffer[:-1]
            elif len(self.buffer) < 40:
                self.buffer += char
            else:
                self.buffer = ""
                print("Linea demasiado larga")
        now = ticks_ms()
        elapsed = ticks_diff(now, self.last_ms)
        if elapsed >= 1000:
            self.print_status(elapsed)
            self.last_ms = now
        return True

    def print_status(self, elapsed=None):
        s = self.controller.get_status()
        if elapsed is not None:
            delta = (s["raw_edges"] - self.last_edges) % s["counter_modulus"]
            print("Zero Cross: {} en {} ms ({:.1f}/s)".format(
                delta, elapsed, delta * 1000.0 / elapsed))
            self.last_edges = s["raw_edges"]
        frequency = s["frequency_hz"]
        print("Frecuencia: " + ("{:.2f} Hz".format(frequency) if frequency else "sin medida valida"))
        print("Ciclos solicitados: {}/60".format(s["requested_cycles"]))
        print("Ciclos activos programados: {}".format(s["active_cycles"]))
        print("Ciclos inactivos programados: {}".format(s["inactive_cycles"]))
        print("Potencia nominal: {:.2f} %".format(s["power_percent"]))
        print("Periodo medio: {:.1f} us".format(s["mean_half_period_us"]))
        print("Sincronizacion: {} | fallo: {}".format(
            "OK" if s["synchronized"] else "NO", s["fault"]))
        print("SSR: {} | GPIO de control: {}".format(
            "ENABLED" if s["enabled"] else "DISABLED",
            "HIGH" if s["output_high"] else "LOW"))
        print("Rechazadas: {} | perdidas: {} | errores de tiempo: {}".format(
            s["rejected_edges"], s["sync_losses"], s["timing_errors"]))
        print("Ciclos programados acumulados: {} | conduccion fisica: NO MEDIDA".format(
            s["cycles_programmed"]))


# Fuente: preparar_prueba_gp9.py
"""Prepara GP9 en STOP. La autoprueba solicita exclusivamente 0 ciclos.

Ejecutar en la Pico con los modulos instalados, o usar el archivo autonomo
generado por generar_prueba_gp9.py desde el equipo.
"""
from machine import disable_irq, enable_irq
from time import ticks_ms, ticks_diff, sleep_ms, sleep_us




def comprobar_en_cero(controller):
    print("AUTOPRUEBA GP9: exclusivamente 0 ciclos, salida LOW.")
    controller.set_cycles(0)
    controller.start()
    inicio = ticks_ms()
    while not controller.is_synchronized():
        if ticks_diff(ticks_ms(), inicio) >= 1500:
            raise RuntimeError("No se adquirio sincronizacion en GP8")
        estado = controller.get_status()
        if estado["fault"] != "NONE":
            raise RuntimeError("Fallo durante adquisicion: " + estado["fault"])
        sleep_ms(5)
    estado = controller.get_status()
    if estado["output_high"]:
        raise RuntimeError("GP9 debe permanecer LOW durante autoprueba")
    print("GP8 sincronizado: {:.3f} Hz; PIO SM{} inicializada.".format(
        estado["frequency_hz"], PIO_SM))

    # Prueba de preparacion, sin potencia: bloquear entrega de IRQ durante
    # 32 ms. PIO debe agotar su watchdog sin ayuda del interprete.
    irq_state = disable_irq()
    try:
        sleep_us(32000)
        nivel_durante_bloqueo = controller._output.value()
    finally:
        enable_irq(irq_state)
    sleep_ms(5)
    estado = controller.get_status()
    if (nivel_durante_bloqueo != 0 or estado["output_high"]
            or estado["enabled"] or estado["fault"] != "SIGNAL_TIMEOUT"):
        raise RuntimeError("Revisar watchdog PIO: " + estado["fault"])
    print("Watchdog PIO: SIGNAL_TIMEOUT enclavado; GP9 LOW; sin rearme automatico.")
    controller.stop()


def main():
    controller = crear_controlador()
    try:
        comprobar_en_cero(controller)
        # Nueva instancia para comenzar la prueba manual con contadores limpios.
        controller.close()
        controller = crear_controlador()
        controller.set_cycles(CICLOS_RESISTENCIAS)
        print("LISTO GP9: STOP, solicitud {}/60, GP10 sin cambios.".format(
            CICLOS_RESISTENCIAS))
        print("Para iniciar manualmente: escribir 30 y luego START, cada uno con Enter.")
        print("STOP o 0 apagan; SALIR termina. Anticipacion inicial: 500 us, aun sin calibrar.")
        console = BurstConsole(controller)
        while console.service():
            sleep_ms(10)
    finally:
        controller.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Prueba detenida, GP9 LOW.")

