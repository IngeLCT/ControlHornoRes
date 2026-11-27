"""PT100: conversion CVD y filtro exponencial sobre una muestra cada 100 ms."""
import asyncio
import time
from machine import ADC, Pin
from math import sqrt
from config import PT100_PERIOD_MS, FACTOR_CVD_FILTRADA

VREF = 3.3
ADC_MAX = 65535
I_MA = 0.95
R0 = 100.0
A_PT = 3.9083e-3
B_PT = -5.775e-7
ALFA_FILTRO = 0.8
GANANCIA = 14.44


def leer_temperatura_cvd(resistencia, temp_anterior):
    # Rama CVD para T >= 0 C. Una resistencia fuera de dominio no es valida.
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
        self.temp_cvd_filt = None

    def read(self, factor=FACTOR_CVD_FILTRADA):
        raw = self.adc.read_u16()
        volts = raw * VREF / ADC_MAX
        if 0 < raw < ADC_MAX:
            resistencia = volts / self.ganancia * 1000 / I_MA
            temp_cvd, self.temp_cvd_filt = leer_temperatura_cvd(
                resistencia, self.temp_cvd_filt
            )
            return {"valid": temp_cvd is not None, "volts": volts,
                    "resistance_ohm": resistencia,
                    "cvd_valid": temp_cvd is not None,
                    "cvd_temperature_c": temp_cvd,
                    "cvd_filtered_c": (self.temp_cvd_filt * factor
                                       if self.temp_cvd_filt is not None else None)}
        self.temp_cvd_filt = None
        return {"valid": False, "volts": volts,
                "resistance_ohm": None, "cvd_valid": False,
                "cvd_temperature_c": None, "cvd_filtered_c": None}


async def temperature_task(state, sensor):
    siguiente = time.ticks_ms()
    while True:
        reading = sensor.read(state.cvd_factor)
        state.update_temperature(reading)
        siguiente = time.ticks_add(siguiente, PT100_PERIOD_MS)
        espera = time.ticks_diff(siguiente, time.ticks_ms())
        if espera <= 0:
            siguiente = time.ticks_ms()
        await asyncio.sleep(max(0, espera) / 1000)
