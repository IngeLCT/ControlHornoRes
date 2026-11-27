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
