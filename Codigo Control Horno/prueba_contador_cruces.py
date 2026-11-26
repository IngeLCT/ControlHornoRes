"""Contador de Zout GP8 en ventanas fijas de 1 s. GP9 permanece LOW.

Ejecutar con F5 en Thonny. No importa Burst Fire, no activa SSR ni toca GP10.
Los conteos son flancos observados; no demuestran conduccion de la carga.
"""
from array import array
from machine import Pin, disable_irq, enable_irq
from time import ticks_us, ticks_diff, ticks_add
import micropython

micropython.alloc_emergency_exception_buf(128)

# Columnas por ventana, todas preasignadas antes de habilitar la IRQ.
RAW, RISE, FALL, REPEAT, SHORT, LONG = 0, 1, 2, 3, 4, 5
NDT, SUMDT, MINDT, MAXDT, NPER, SUMPER, SECOND = 6, 7, 8, 9, 10, 11, 12
FIELDS = 13
SLOTS = 8
SECOND_US = 1000000
MASK = 0x0fffffff


class ContadorCruces:
    def __init__(self, pin=8):
        self.pin = Pin(pin, Pin.IN, Pin.PULL_DOWN)
        self.data = array("i", [0] * (FIELDS * SLOTS))
        self.write_slot = 0
        self.read_slot = 0
        self.pending = 0
        self.lost_reports = 0
        self.second = 0
        self.window_start = ticks_us()
        self.last_us = -1
        self.last_level = -1
        self.last_rise = -1
        self.callback = self._edge
        self.pin.irq(handler=self.callback,
                     trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, hard=True)

    def _roll(self, now):
        # La ISR asigna el flanco a su ventana antes de contarlo.
        # El bucle principal tambien cierra ventanas cuando no llega senal.
        while ticks_diff(now, self.window_start) >= SECOND_US:
            base = self.write_slot * FIELDS
            self.second = (self.second + 1) & MASK
            self.data[base + SECOND] = self.second
            if self.pending < SLOTS - 1:
                self.pending += 1
            else:
                self.read_slot = (self.read_slot + 1) % SLOTS
                self.lost_reports = (self.lost_reports + 1) & MASK
            self.write_slot = (self.write_slot + 1) % SLOTS
            base = self.write_slot * FIELDS
            i = 0
            while i < FIELDS:
                self.data[base + i] = 0
                i += 1
            self.window_start = ticks_add(self.window_start, SECOND_US)

    def _edge(self, pin):
        now = ticks_us()
        level = pin.value()
        self._roll(now)
        base = self.write_slot * FIELDS
        self.data[base + RAW] = (self.data[base + RAW] + 1) & MASK
        kind = RISE if level else FALL
        self.data[base + kind] = (self.data[base + kind] + 1) & MASK
        if level == self.last_level:
            self.data[base + REPEAT] = (self.data[base + REPEAT] + 1) & MASK
        if self.last_us >= 0:
            dt = ticks_diff(now, self.last_us)
            # NO filtrar el conteo bruto: conservar tambien el ruido observado.
            if dt < 6000:
                self.data[base + SHORT] = (self.data[base + SHORT] + 1) & MASK
            elif dt > 11000:
                self.data[base + LONG] = (self.data[base + LONG] + 1) & MASK
            else:
                self.data[base + NDT] += 1
                self.data[base + SUMDT] += dt
                if not self.data[base + MINDT] or dt < self.data[base + MINDT]:
                    self.data[base + MINDT] = dt
                if dt > self.data[base + MAXDT]:
                    self.data[base + MAXDT] = dt
        if level:
            if self.last_rise >= 0:
                period = ticks_diff(now, self.last_rise)
                if 12000 <= period <= 22000:
                    self.data[base + NPER] += 1
                    self.data[base + SUMPER] += period
            self.last_rise = now
        self.last_us = now
        self.last_level = level

    def read(self):
        result = [0] * FIELDS  # Asignacion fuera de ISR/seccion critica.
        irq_state = disable_irq()
        try:
            self._roll(ticks_us())
            if not self.pending:
                return None
            base = self.read_slot * FIELDS
            i = 0
            while i < FIELDS:
                result[i] = self.data[base + i]
                i += 1
            self.read_slot = (self.read_slot + 1) % SLOTS
            self.pending -= 1
        finally:
            enable_irq(irq_state)
        return result

    def close(self):
        self.pin.irq(handler=None)


def imprimir(r, nivel, perdidos):
    hz = "{:.3f}".format(1000000.0 * r[NPER] / r[SUMPER]) if r[NPER] else "--"
    dt = "{:.1f}".format(r[SUMDT] / r[NDT]) if r[NDT] else "--"
    if r[RAW] == 0:
        estado = "SIN SENAL"
    elif r[SHORT] or r[LONG] or r[REPEAT]:
        estado = "REVISAR INTERVALOS"
    elif r[RAW] == 120 and r[RISE] == 60 and r[FALL] == 60:
        estado = "120 FLANCOS / 60 CICLOS-REF"
    else:
        estado = "REVISAR CONTEO / FRECUENCIA"
    print("s={:05d} | ventana=1.000000 s | flancos={} | subidas={} | bajadas={} | ciclos_ref={} | Hz={}".format(
        r[SECOND], r[RAW], r[RISE], r[FALL], r[RISE], hz))
    print("  dt medio={} us min={} max={} | cortos={} largos={} repetidos={} | GP8={} GP9=LOW | {} | reportes perdidos={}".format(
        dt, r[MINDT], r[MAXDT], r[SHORT], r[LONG], r[REPEAT], nivel, estado, perdidos))


def main():
    from time import sleep_ms
    import sys
    import os
    # Cambiar GP9 a salida SIO LOW; esta prueba no instancia PIO ni PWM.
    ssr = Pin(9, Pin.OUT, value=0)
    counter = None
    try:
        print("CONTADOR DE CRUCES POR CERO - SOLO ENTRADA GP8")
        print("Firmware:", sys.implementation)
        print("Placa:", os.uname().machine)
        print("GP9=LOW; GP10 sin cambios. Detener con Ctrl+C o boton STOP de Thonny.")
        print("Esperado a 60 Hz: 120 flancos/s = 60 subidas + 60 bajadas.")
        print("Intervalo nominal: 8333 us; periodo entre subidas: 16667 us.")
        print("La primera ventana al encender el detector puede quedar parcial.")
        counter = ContadorCruces(8)
        print("LISTO: contador iniciado. Puedes encender el detector de cruce por cero.")
        while True:
            result = counter.read()
            if result is not None:
                imprimir(result, counter.pin.value(), counter.lost_reports)
            sleep_ms(10)  # Solo espera de consola; el conteo se hace por IRQ.
    except KeyboardInterrupt:
        print("Contador detenido.")
    finally:
        if counter is not None:
            counter.close()
        ssr.value(0)
        print("GP9 permanece LOW.")


if __name__ == "__main__":
    main()
