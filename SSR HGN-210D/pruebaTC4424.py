from machine import Pin, PWM
from time import sleep

# Prueba de banco. Mantener los 120 V desconectados.
gp9 = Pin(9, Pin.OUT, value=0)
gp10 = Pin(10, Pin.OUT, value=0)
canal_a = None
canal_b = None

try:
    canal_a = PWM(gp9, freq=500, duty_u16=0)
    canal_b = PWM(gp10, freq=1000, duty_u16=0)

    canal_a.duty_u16(16384)  # 25 %
    canal_b.duty_u16(49152)  # 75 %
    print("GP9: 500 Hz al 25 %. GP10: 1 kHz al 75 %.")
    sleep(30)
finally:
    for canal in (canal_a, canal_b):
        if canal is not None:
            canal.duty_u16(0)
            canal.deinit()

    gp9.init(Pin.OUT, value=0)
    gp10.init(Pin.OUT, value=0)
    print("Salidas apagadas.")
