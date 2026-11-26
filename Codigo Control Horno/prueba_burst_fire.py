"""Ejecutar en Pico 2 W desde Thonny; empezar sin carga de red."""
from time import sleep_ms
from config_horno import crear_controlador, CICLOS_RESISTENCIAS
from consola_burst import BurstConsole


def main():
    controller = crear_controlador()
    try:
        controller.set_cycles(CICLOS_RESISTENCIAS)
        console = BurstConsole(controller)
        while console.service():
            sleep_ms(10)  # Solo cede CPU; PIO/IRQ controlan los ciclos.
    finally:
        controller.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Prueba detenida, GP9 LOW.")
