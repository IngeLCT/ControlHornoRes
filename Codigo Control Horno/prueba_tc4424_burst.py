"""Adaptacion de la prueba TC4424 existente: solo GP9 deja de usar PWM.

GP10 conserva exactamente PWM de 1 kHz al 75 % de la prueba original.
Prueba de banco de 30 s, sin 120 V. Requiere START por consola para GP9.
"""
from machine import Pin, PWM
from time import sleep_ms, ticks_ms, ticks_diff
from config_horno import crear_controlador, CICLOS_RESISTENCIAS, FAN_PIN
from consola_burst import BurstConsole


def main():
    gp10 = Pin(FAN_PIN, Pin.OUT, value=0)
    canal_b = None
    controller = None
    try:
        controller = crear_controlador()
        controller.set_cycles(CICLOS_RESISTENCIAS)
        canal_b = PWM(gp10, freq=1000, duty_u16=0)
        canal_b.duty_u16(49152)  # GP10: original, 75 %.
        print("GP9: Burst Fire en STOP. GP10: 1 kHz al 75 %. Banco: 30 s.")
        console = BurstConsole(controller)
        inicio = ticks_ms()
        while ticks_diff(ticks_ms(), inicio) < 30000 and console.service():
            sleep_ms(10)
    finally:
        if controller is not None:
            controller.close()
        if canal_b is not None:
            canal_b.duty_u16(0)
            canal_b.deinit()
        gp10.init(Pin.OUT, value=0)
        print("Salidas apagadas.")


if __name__ == "__main__":
    main()
