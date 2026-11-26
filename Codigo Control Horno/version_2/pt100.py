"""Calibracion y calculos copiados sin cambios de la prueba PT100 original."""
from machine import ADC, Pin

VREF = 3.3
ADC_MAX = 65535
I_MA = 0.95
R0 = 100.0
ALPHA_PT = 0.00385
ALFA_FILTRO = 0.3
CAL_BAJA = (30.2, 29935) #(30.2, 29935 )28.8, 30019.0
CAL_ALTA = (75.1, 49695.0) #( )
PERIODO_MS = 1000


def ajustar_adc():
    temp_ref, raw_ref = CAL_BAJA  # (28.8, 30019.0) 36.4
    ganancia = 14.44

    r_ref = R0 * (1 + ALPHA_PT * temp_ref)
    v_ref_amplificado = (I_MA / 1000) * r_ref * ganancia
    offset_raw = raw_ref - v_ref_amplificado * ADC_MAX / VREF

    return offset_raw, ganancia


def leer_temperatura(raw, offset_raw, ganancia, temp_anterior):
    v_out = raw  * VREF / ADC_MAX
    v_rtd = v_out / ganancia
    resistencia = v_rtd * 1000 / I_MA
    temp = (resistencia - R0) / (ALPHA_PT * R0)
    if temp_anterior is None:
        temp_anterior = temp
    temp_filt = ALFA_FILTRO * temp + (1 - ALFA_FILTRO) * temp_anterior
    return resistencia, temp, temp_filt


class PT100Reader:
    def __init__(self, pin=27):
        self.adc = ADC(Pin(pin))
        self.offset_raw, self.ganancia = ajustar_adc()
        self.temp_filt = None

    def read(self):
        raw = sum(self.adc.read_u16() for _ in range(16)) / 16
        volts = raw * VREF / ADC_MAX
        if 0 < raw < ADC_MAX:
            resistencia, temp, self.temp_filt = leer_temperatura(
                raw, self.offset_raw, self.ganancia, self.temp_filt
            )
            return {"valid": True, "raw": raw, "volts": volts,
                    "resistance_ohm": resistencia, "temperature_c": temp,
                    "filtered_c": self.temp_filt}
        self.temp_filt = None
        return {"valid": False, "raw": raw, "volts": volts,
                "resistance_ohm": None, "temperature_c": None,
                "filtered_c": None}
