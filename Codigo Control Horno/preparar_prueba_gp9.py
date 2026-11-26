"""Prepara GP9 en STOP. La autoprueba solicita exclusivamente 0 ciclos.

Ejecutar en la Pico con los modulos instalados, o usar el archivo autonomo
generado por generar_prueba_gp9.py desde el equipo.
"""
from machine import disable_irq, enable_irq
from time import ticks_ms, ticks_diff, sleep_ms, sleep_us
from config_horno import crear_controlador, CICLOS_RESISTENCIAS, PIO_SM
from consola_burst import BurstConsole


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
