"""Configuracion del hardware, Wi-Fi, SensorWatts y servidor Web."""

# Hardware y control de resistencias.
ZC_PIN = 8
SSR_PIN = 9
FAN_PIN = 10  # Reservado. Este proyecto no cambia el control del ventilador.
PT100_PIN = 27
STOP_PIN = None
CICLOS_RESISTENCIAS = 0
ANTICIPACION_US = 500  # Valor INICIAL: ajustar con osciloscopio y SSR real.
TIMEOUT_US = 25000
PIO_SM = 8  # PIO2/SM0 del RP2350; reservar para este modulo (separado del Wi-Fi).


def crear_controlador():
    from burst_fire import BurstFireController
    return BurstFireController(
        zero_cross_pin=ZC_PIN, output_pin=SSR_PIN,
        advance_us=ANTICIPACION_US, timeout_us=TIMEOUT_US,
        state_machine=PIO_SM, stop_pin=STOP_PIN)


# Red local y servidor Web.
SSID = "LCT"
CLAVE = "7773180940"
IP_SENSORWATTS = "192.168.1.211"  # Ejemplo: "192.168.1.50"

WEB_PORT = 80
SENSORWATTS_PORT = 80
SENSORWATTS_PATH = "/readings"
SENSORWATTS_PERIOD_MS = 1000
SENSORWATTS_TIMEOUT_MS = 1500
SENSORWATTS_STALE_MS = 3500
SENSORWATTS_FIELDS = {"voltage_v": "voltaje", "current_a": "corriente", "power_w": "potencia"}
WEB_REQUEST_TIMEOUT_MS = 2500
WEB_MAX_CLIENTS = 4

# PID: valores iniciales ajustables, pendientes de afinacion con el horno real.
PID_KP = 2.0       # % / grado C
PID_KI = 0.03      # % / (grado C * segundo)
PID_KD = 10.0      # % * segundo / grado C
PID_PERIOD_MS = 1000
PID_D_FILTER_S = 2.0
PID_TEMP_STALE_MS = 1000
PID_TEMP_LIMIT_C = 320.0
