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
