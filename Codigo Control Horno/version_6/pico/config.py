"""Configuracion del hardware, Wi-Fi y API de la Pico V6."""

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
WEB_PORT = 80
WEB_REQUEST_TIMEOUT_MS = 1500
WEB_MAX_CLIENTS = 4  # Estado/orden, heartbeat y parada tienen conexiones separadas.
HOST_TIMEOUT_MS = 5000  # Tiempo maximo sin autorizacion reciente de la app.

# PID: valores iniciales ajustables, pendientes de afinacion con el horno real.
PID_KP = 2.0       # % / grado C
PID_KI = 0.01      # % / (grado C * segundo)
PID_KD = 0.0      # % * segundo / grado C
PT100_PERIOD_MS = 100
PID_D_FILTER_S = 2.0
PID_TEMP_STALE_MS = 1000
PID_TEMP_LIMIT_C = 320.0
